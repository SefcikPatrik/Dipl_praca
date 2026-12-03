"""Kvalita ESEF správ ako ground truth: dá sa každému číselnému tagu veriť a nájsť ho vo vytlačenej správe?

Poloha tagu
-----------
ESEF (Inline XBRL) súradnice čísel neobsahuje. Pred tlačou preto obsah každého ix:nonFraction obalíme
odkazom <a href="https://fact.invalid/<poradie>">. Chrome pri tlači do PDF zapíše každý odkaz ako
anotáciu s obdĺžnikom, takže pre každý tag poznáme presnú stranu a polohu (nie hľadaním textu).
Tag bez odkazu v PDF nie je viditeľný (ix:hidden, display:none).

Kontroly na každom číselnom tagu
--------------------------------
  located        - tag je viditeľný vo vytlačenej správe (má polohu)
  text_match     - číslice textu na tejto polohe = číslice zobrazenej hodnoty tagu
  period_status  - rok obdobia tagu vs. rok v hlavičke stĺpca nad číslom (alebo v názve riadku vľavo):
                   match / mismatch / unknown (hlavička bez roku)
  scale_status   - scale tagu vs. jednotka uvedená na strane ("tis. EUR", "mil. EUR"): match / mismatch / unknown
  decimals_ok    - decimals zodpovedá zobrazenej presnosti (decimals = -scale)
  unit_ok        - peňažný tag má jednotku EUR
  known_error    - fakt označila kontrola s overenou presnosťou (xbrl_checks): súčet, znamienko voči
                   nasledujúcemu roku, duplicitný fakt s inou hodnotou
  display_negative / xbrl_negative - znamienko na strane a v XBRL (len informácia, konvencie sa môžu líšiť)
  clean          - located & text_match & period nie mismatch & scale nie mismatch & unit_ok & bez known_error
                   (decimals_ok a údaje o firme sa hlásia ako výhrada, hodnotu čísla nemenia)

Kontroly dokumentu: entita (LEI a údaje o firme z entity_verify), podiel čistých tagov, verdikt.

Výstupy (results/reports/esef_quality/):
  <dokument>/located.pdf  - vytlačená správa s odkazmi na tagy
  <dokument>/facts.csv    - všetky číselné tagy s polohou a výsledkami kontrol
  summary.csv             - jeden riadok na správu

Spustenie:
    .venv\\Scripts\\python -m reports.esef_quality --stage render --workers 3
    .venv\\Scripts\\python -m reports.esef_quality --stage analyze
"""
import argparse
import hashlib
import re
import subprocess
import tempfile
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import pymupdf
from lxml import etree

from ocr.engines import ROOT
from reports.compare_ocr_tags import CHROME
from reports.download import MANIFEST
from reports.esef import NS, load_package, parse_facts

OUT = ROOT / "results" / "reports" / "esef_quality"
XBRL_CHECKS = ROOT / "results" / "reports" / "xbrl_checks"
ENTITY_CHECKS = ROOT / "results" / "reports" / "entity_verify" / "checks.csv"
LINK_PREFIX = "https://fact.invalid/"
# kontroly z xbrl_checks, ktorých nálezy sú chyby s overenou presnosťou
KNOWN_ERROR_CHECKS = {"calculation", "calculation_sign", "next_year_sign", "duplicate"}

YEAR_WORD = re.compile(r"^\D{0,3}((?:19|20)\d\d)\D{0,3}$")
DATE_WORD = re.compile(r"^\d{1,2}\.\s?\d{1,2}\.\s?((?:19|20)\d\d)\D{0,2}$")
YEAR_IN_TEXT = re.compile(r"(19|20)\d\d")
MONTH_WORDS = re.compile(r"januá?r\w*|február\w*|mar(ec|ca|ci)\w*|apríl\w*|máj\w*|jún\w*|júl\w*|august\w*|"
                         r"septemb\w*|októb\w*|novemb\w*|decemb\w*|january|february|march|april|june|july|"
                         r"september|october|november|december|pozn\w*|note\w*")
TITLE_PERIOD = re.compile(r"končiac\w* sa|year ended|period ended")
OPENING = re.compile(r"\b1\.?\s*(januá?r|january)|\b1\.\s?1\b|začiatku|počiatočn|beginning|opening")
# riadok so stavom k dátumu ("Stav k 31. decembru 2024", "1. január 2021", "Equity as at 31 December 2020")
ROW_PERIOD = re.compile(r"\bk\s|\bku\s|\bstav\b|\bstavu?\b|zostatok|balance|as at|31\.?\s*(decemb|12\.)|"
                        r"december 31|\b1\.?\s*(januá?r|january)|\b1\.\s?1\b")
THOUSANDS = re.compile(r"tis\.|tisíc|thousand|(€|eur)\s?['‘’]?000|teur|v tis", re.I)
MILLIONS = re.compile(r"mil\.\s*(eur|€)|milión|million|mio\.?\s*(eur|€)", re.I)


# ---------------------------------------------------------------- dokumenty

def select_documents() -> pd.DataFrame:
    """Všetky ESEF podania; pri každom aj to, či je posledné a či nie je kópiou iného podania."""
    m = pd.read_csv(MANIFEST, dtype=str)
    m = m[m.format.isin(["esef", "esef_nested"])].copy()
    m["submission_no"] = m["submission_no"].astype(int)
    m["doc"] = [Path(p).stem for p in m.organized_path]
    last = m.groupby(["bank", "year", "report_type"])["submission_no"].transform("max")
    m["latest"] = m["submission_no"] == last
    digests = []
    for row in m.itertuples():
        with zipfile.ZipFile(ROOT / row.organized_path) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".xhtml"))
            digests.append(hashlib.sha256(z.read(name)).hexdigest())
    m["xhtml_sha256"] = digests
    m = m.sort_values(["bank", "year", "submission_no", "report_type"])
    m["duplicate_of"] = ""
    first = {}
    for idx, row in m.iterrows():
        if row.xhtml_sha256 in first:
            m.at[idx, "duplicate_of"] = first[row.xhtml_sha256]
        else:
            first[row.xhtml_sha256] = row.doc
    return m.reset_index(drop=True)


# ---------------------------------------------------------------- tlač s polohou tagov

def render_located(package: Path, pdf_path: Path) -> Path:
    """Vytlačí XHTML do PDF tak, že každý ix:nonFraction je odkaz s jeho poradovým číslom."""
    if pdf_path.exists():
        return pdf_path
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(package) as z:
        z.extractall(tmp)   # XHTML odkazuje na obrázky v balíku
        xhtml = next(Path(tmp).rglob("*.xhtml"))
        root = etree.parse(str(xhtml), etree.XMLParser(huge_tree=True, recover=True)).getroot()
        for i, el in enumerate(root.iter(f"{{{NS['ix']}}}nonFraction")):
            link = etree.Element(f"{{{NS['xhtml']}}}a", href=f"{LINK_PREFIX}{i}",
                                 style="color:inherit;text-decoration:none")
            link.text, el.text = el.text, None
            for child in list(el):
                link.append(child)
            el.append(link)
        xhtml.write_bytes(etree.tostring(root, xml_declaration=True, encoding="utf-8"))
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={pdf_path}", xhtml.as_uri()],
                       check=True, capture_output=True, timeout=1800)
    return pdf_path


def _render_job(organized_path: str, doc: str) -> str:
    render_located(ROOT / organized_path, OUT / doc / "located.pdf")
    return doc


def render_all(workers: int):
    docs = select_documents()
    with ProcessPoolExecutor(workers) as pool:
        jobs = [pool.submit(_render_job, r.organized_path, r.doc) for r in docs.itertuples()]
        for job in as_completed(jobs):
            print("rendered", job.result(), flush=True)


# ---------------------------------------------------------------- poloha a kontroly tagov

def fact_rects(pdf: pymupdf.Document) -> dict[int, tuple[int, pymupdf.Rect]]:
    """Poradie tagu -> (strana od 0, obdĺžnik). Zalomený tag má viac obdĺžnikov, spojíme tie na prvej strane."""
    out = {}
    for page in pdf:
        for link in page.get_links():
            uri = link.get("uri") or ""
            if not uri.startswith(LINK_PREFIX):
                continue
            i = int(uri[len(LINK_PREFIX):])
            if i not in out:
                out[i] = (page.number, pymupdf.Rect(link["from"]))
            elif out[i][0] == page.number:
                out[i] = (page.number, out[i][1] | link["from"])
    return out


def digits(text: str) -> str:
    return re.sub(r"\D", "", str(text))


def word_year(text: str) -> int | None:
    m = YEAR_WORD.match(text) or DATE_WORD.match(text)
    return int(m.group(1)) if m else None


def is_header_line(words: list, word) -> bool:
    """Riadok s rokom je hlavička stĺpca, ak okrem dátumov neobsahuje bežný text.

    Vylúči napr. záhlavie strany "Výročná správa 2024" alebo nadpis "za rok končiaci sa 31. decembra 2023".
    """
    line = [w for w in words if w[5] == word[5] and w[6] == word[6]]   # rovnaký blok a riadok
    text = " ".join(w[4] for w in line)
    text = MONTH_WORDS.sub(" ", YEAR_IN_TEXT.sub(" ", text.lower()))
    return not re.search(r"[^\W\d_]{4,}", text)


def row_label(words: list, rect: pymupdf.Rect) -> str:
    """Text vľavo od čísla v tom istom riadku."""
    yc = (rect.y0 + rect.y1) / 2
    line = sorted((w for w in words if abs((w[1] + w[3]) / 2 - yc) < 3 and w[2] <= rect.x0 + 1), key=lambda w: w[0])
    return " ".join(w[4] for w in line)


def word_year_in(text: str) -> bool:
    return any(word_year(t) for t in text.split())


def group_lines(words: list, keep) -> list[list]:
    """Slová spĺňajúce podmienku zoskupené po riadkoch (blok, riadok) a zoradené zľava."""
    lines = {}
    for w in words:
        if keep(w):
            lines.setdefault((w[5], w[6]), []).append(w)
    return [sorted(ws, key=lambda w: w[0]) for ws in lines.values()]


def balance_year(label: str) -> int | None:
    """Rok okamihu z názvu riadku so stavom ("Stav k 31. decembru 2024" -> 2024, "Stav k 1. januáru 2024" -> 2023)."""
    text = label.lower()
    if not ROW_PERIOD.search(text):
        return None
    years = [y for y in (word_year(t) for t in text.split()) if y]
    if not years:
        return None
    return years[-1] - 1 if OPENING.search(text) else years[-1]


def header_year(words: list, rect: pymupdf.Rect, duration: bool) -> tuple[int | None, str]:
    """Rok konca obdobia čísla podľa toho, čo je na strane vytlačené.

    Poradie zdrojov:
      row     - názov riadku so stavom k dátumu ("Stav k 31. decembru 2024"); len pre okamihy
      section - pohyb za rok vo výkaze zmien VI: najbližší riadok so stavom nad číslom
                (začiatočný stav roka R -> pohyby za R; konečný stav roka R -> pohyby za R+1)
      column  - hlavička stĺpca nad číslom (riadok obsahuje len roky/dátumy)
      title   - nadpis výkazu "za rok končiaci sa 31. decembra R"; len pre obdobia a len ak strana
                nemá riadky so stavmi viacerých rokov
    """
    # popis riadku: najprv presne v riadku čísla; ak tam nie je, popis môže byť rozdelený do viacerých
    # riadkov a o pár bodov vyššie než číslo (okno -8 až +3 bodov)
    exact = row_label(words, rect).lower()
    yc = (rect.y0 + rect.y1) / 2
    near = sorted((w for w in words if w[2] <= rect.x0 + 1 and yc - 8 <= (w[1] + w[3]) / 2 <= yc + 3),
                  key=lambda w: (round(w[1]), w[0]))
    window = " ".join(w[4] for w in near).lower()
    has_text = bool(re.search(r"[^\W\d_]{3,}", exact))
    opening = bool(OPENING.search(exact if has_text else window))
    if not duration:
        year = balance_year(exact)
        # popis bez textu v riadku čísla, alebo "31. december" s rokom o riadok nižšie: použijeme okno
        if year is None and (not has_text or (ROW_PERIOD.search(exact) and not word_year_in(exact))):
            year = balance_year(window)
        if year:
            return year, "row"

    # riadky so stavom vľavo nad číslom
    balances = []
    for ws in group_lines(words, lambda w: w[2] <= rect.x0 and w[3] <= rect.y0 + 1):
        text = " ".join(w[4] for w in sorted(ws, key=lambda w: w[0])).lower()
        year = balance_year(text)
        # riadok so stavom je riadok tabuľky: vpravo od neho sú čísla (nadpis výkazu čísla nemá)
        right, yl = ws[-1][2], (ws[0][1] + ws[0][3]) / 2
        has_numbers = any(w[0] > right + 5 and abs((w[1] + w[3]) / 2 - yl) < 8 and re.search(r"\d|^[–-]$", w[4])
                          for w in words)
        if year and has_numbers:
            balances.append((max(w[3] for w in ws), year, text))

    above = [w for w in words if w[3] <= rect.y0 + 1 and w[2] >= rect.x0 - 3 and w[0] <= rect.x1 + 3
             and word_year(w[4]) and is_header_line(words, w)]
    column = max(above, key=lambda w: w[3]) if above else None

    if duration and balances:
        y, year, text = max(balances)
        if column is None or y > column[3]:          # riadok so stavom je bližšie než hlavička stĺpca
            return year + 1, "section"
    if column is not None:
        year = word_year(column[4])
        return (year - 1 if opening else year), "column"
    if duration:
        titles = []
        for w in words:
            if w[3] <= rect.y0 + 1 and word_year(w[4]):
                block = " ".join(x[4] for x in words if x[5] == w[5]).lower()
                if TITLE_PERIOD.search(block) and len(block.split()) <= 15:   # nadpis, nie odsek textu
                    titles.append(w)
        if titles and len({b[1] for b in balances}) <= 1:
            return word_year(max(titles, key=lambda w: w[3])[4]), "title"
    return None, ""


def text_at(words: list, rect: pymupdf.Rect, display: str) -> str:
    """Text vytlačený na mieste tagu.

    Obdĺžnik odkazu môže pri správach prevedených z PDF zasahovať do susedných riadkov a niektoré správy
    kreslia ten istý text viackrát cez seba (tučné písmo). Slová preto zoskupíme po riadkoch, duplicity
    na rovnakom mieste vynecháme a vrátime riadok so zhodnými číslicami, inak riadok najbližší stredu.
    """
    r = rect + (-1, -1, 1, 1)
    kept = []
    for w in words:
        xc, yc = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        if not (r.x0 <= xc <= r.x1 and r.y0 <= yc <= r.y1):
            continue
        box = pymupdf.Rect(w[:4])
        # to isté slovo nakreslené znova takmer na rovnakom mieste (napodobenie tučného písma)
        if any(k[4].strip("()") == w[4].strip("()") and (box & pymupdf.Rect(k[:4])).get_area() > 0.5 * box.get_area()
               for k in kept):
            continue
        kept.append(w)
    rows = {}
    for w in sorted(kept, key=lambda w: w[0]):
        rows.setdefault(round((w[1] + w[3]) / 2), []).append(w[4])
    if not rows:
        return ""
    texts = {y: " ".join(t) for y, t in rows.items()}
    for text in texts.values():
        if digits(text) == digits(display):
            return text
    yc = (rect.y0 + rect.y1) / 2
    return texts[min(texts, key=lambda y: abs(y - yc))]


def page_scale(text: str) -> int | None:
    t, m = bool(THOUSANDS.search(text)), bool(MILLIONS.search(text))
    if t and not m:
        return 3
    if m and not t:
        return 6
    return None


def parse_units(root) -> dict:
    units = {}
    for u in root.iter(f"{{{NS['xbrli']}}}unit"):
        measures = [m.text.strip() for m in u.iter(f"{{{NS['xbrli']}}}measure")]
        units[u.get("id")] = measures[0] if len(measures) == 1 else "/".join(measures)
    return units


def known_errors(doc: str) -> set:
    path = XBRL_CHECKS / f"{doc}.csv"
    if not path.exists():
        return set()
    issues = pd.read_csv(path, dtype=str).fillna("")
    issues = issues[issues["check"].isin(KNOWN_ERROR_CHECKS)]
    return {(r.concept, r.period, r.dimensions) for r in issues.itertuples()}


def period_end_year(period: str) -> int | None:
    m = re.search(r"(\d{4})-\d\d-\d\d$", str(period))
    return int(m.group(1)) if m else None


def analyze_document(row) -> pd.DataFrame:
    pkg = load_package(ROOT / row.organized_path)
    units = parse_units(pkg.root)
    facts = parse_facts(pkg)
    facts["dimensions"] = facts["dimensions"].fillna("")
    numeric = facts[facts["numeric"]].reset_index(drop=True)   # poradie = poradie ix:nonFraction
    numeric["link_no"] = range(len(numeric))

    pdf = pymupdf.open(OUT / row.doc / "located.pdf")
    rects = fact_rects(pdf)
    words_cache, scale_cache = {}, {}
    errors = known_errors(row.doc)

    out = []
    for f in numeric.itertuples():
        rec = {"pdf_page": None, "x0": None, "y0": None, "x1": None, "y1": None, "pdf_text": None,
               "text_match": False, "display_negative": None, "header_year": None, "header_source": "",
               "page_scale": None}
        if f.link_no in rects:
            pno, rect = rects[f.link_no]
            page = pdf[pno]
            if pno not in words_cache:
                words_cache[pno] = page.get_text("words")
                scale_cache[pno] = page_scale(page.get_text())
            words = words_cache[pno]
            inside = text_at(words, rect, f.display_text)
            left = page.get_textbox(pymupdf.Rect(rect.x0 - 8, rect.y0, rect.x0 + 0.5, rect.y1))
            year, source = header_year(words, rect, ".." in str(f.period))
            rec.update({
                "pdf_page": pno + 1, "x0": round(rect.x0, 1), "y0": round(rect.y0, 1),
                "x1": round(rect.x1, 1), "y1": round(rect.y1, 1), "pdf_text": inside,
                "text_match": digits(inside) == digits(f.display_text),
                "display_negative": bool(re.search(r"[(\-−–]\s*$", left) or re.match(r"^\s*[(\-−–]\s*\d", inside)),
                "header_year": year, "header_source": source, "page_scale": scale_cache[pno],
            })
        out.append(rec)
    df = pd.concat([numeric, pd.DataFrame(out)], axis=1)

    df["located"] = df["pdf_page"].notna()
    df["xbrl_negative"] = df["value"] < 0
    end = df["period"].map(period_end_year)
    df["period_status"] = "unknown"
    has = df["header_year"].notna()
    df.loc[has & (df["header_year"] == end), "period_status"] = "match"
    df.loc[has & (df["header_year"] != end), "period_status"] = "mismatch"
    # počiatočný stav otagovaný ako okamih 1. 1. R namiesto 31. 12. R-1: hodnota aj význam sú zrejmé,
    # ide o odlišnú konvenciu, nie o chybu čísla
    jan1 = df["period"].fillna("").str.fullmatch(r"\d{4}-01-01") & (df["header_year"] == end - 1)
    df.loc[jan1, "period_status"] = "jan1_convention"

    df["measure"] = df["unit"].map(units)
    monetary = df["measure"].fillna("").str.fullmatch(r"iso4217:[A-Z]{3}")
    df["unit_ok"] = ~monetary | (df["measure"] == "iso4217:EUR")
    scale = pd.to_numeric(df["scale"], errors="coerce").fillna(0).astype(int)
    df["scale_status"] = "unknown"
    # pomlčka (nula) nemá mierku, preto ju nehodnotíme
    known = monetary & df["page_scale"].notna() & df["display_text"].str.contains(r"\d")
    df.loc[known & (scale == df["page_scale"]), "scale_status"] = "match"
    df.loc[known & (scale != df["page_scale"]), "scale_status"] = "mismatch"
    decimals = pd.to_numeric(df["decimals"], errors="coerce")
    df["decimals_ok"] = ~monetary | decimals.isna() | (decimals == -scale) | ((scale == 0) & (decimals >= 0))

    df["known_error"] = [(c, p, d) in errors for c, p, d in zip(df.concept, df.period, df.dimensions)]
    # clean = číslo sa dá použiť ako ground truth: je viditeľné, sedí text, obdobie, jednotka a nemá známu chybu.
    # Zlé decimals je chyba metadát XBRL (tvrdená presnosť), hodnotu ani význam čísla nemení, preto sa len hlási.
    df["clean"] = (df.located & df.text_match & (df.period_status != "mismatch")
                   & (df.scale_status != "mismatch") & df.unit_ok & ~df.known_error)
    return df


# ---------------------------------------------------------------- súhrn

def entity_status() -> dict:
    """Dokument -> počet nezhôd údajov o firme s registrami (len skutočné nezhody, nie rozdielne definície)."""
    if not ENTITY_CHECKS.exists():
        return {}
    c = pd.read_csv(ENTITY_CHECKS, dtype=str)
    return c.assign(bad=c["status"] == "mismatch").groupby("document")["bad"].sum().to_dict()


def verdict(s: dict) -> tuple[str, str]:
    reasons = []
    if s["located_pct"] < 95:
        reasons.append(f"viditeľných len {s['located_pct']:.0f} % tagov")
    if s["text_match_pct"] < 98:
        reasons.append(f"text na mieste tagu sedí len v {s['text_match_pct']:.0f} %")
    if s["period_mismatch"] > 0.02 * s["numeric_facts"]:
        reasons.append(f"{s['period_mismatch']} tagov s iným rokom, než je vytlačený pri čísle")
    if s["scale_mismatch"]:
        reasons.append(f"{s['scale_mismatch']} tagov s inou jednotkou ako strana")
    if s["decimals_bad"]:
        reasons.append(f"{s['decimals_bad']} tagov so zlým decimals")
    if s["known_errors"]:
        reasons.append(f"{s['known_errors']} tagov s chybou (súčet/znamienko/duplicita)")
    if s["entity_mismatch"]:
        reasons.append(f"{s['entity_mismatch']} nezhôd údajov o firme s registrami")
    if s["clean_pct"] >= 95:
        return ("použiteľná" if not reasons else "použiteľná s výhradou"), "; ".join(reasons)
    if s["clean_pct"] >= 80:
        return "čiastočne", "; ".join(reasons)
    return "nepoužiteľná", "; ".join(reasons)


def analyze_all():
    docs = select_documents()
    entity = entity_status()
    rows = []
    for row in docs.itertuples():
        df = analyze_document(row)
        df.to_csv(OUT / row.doc / "facts.csv", index=False, encoding="utf-8")
        loc = df[df.located]
        s = {
            "doc": row.doc, "bank": row.bank, "year": int(row.year), "report_type": row.report_type,
            "submission_no": row.submission_no, "latest": row.latest, "duplicate_of": row.duplicate_of,
            "numeric_facts": len(df),
            "located_pct": 100 * df.located.mean(),
            "text_match_pct": 100 * loc.text_match.mean() if len(loc) else 0.0,
            "period_match": int((df.period_status == "match").sum()),
            "period_mismatch": int((df.period_status == "mismatch").sum()),
            "period_unknown": int((loc.period_status == "unknown").sum()),
            "period_jan1": int((df.period_status == "jan1_convention").sum()),
            "scale_match": int((df.scale_status == "match").sum()),
            "scale_mismatch": int((df.scale_status == "mismatch").sum()),
            "decimals_bad": int((~df.decimals_ok).sum()),
            "unit_bad": int((~df.unit_ok).sum()),
            "known_errors": int(df.known_error.sum()),
            "sign_differs_pct": 100 * (loc.display_negative != loc.xbrl_negative).mean() if len(loc) else 0.0,
            "in_html_table_pct": 100 * df["table"].notna().mean(),
            "entity_mismatch": int(entity.get(row.doc, 0)),
            "clean": int(df.clean.sum()),
            "clean_pct": 100 * df.clean.mean(),
        }
        s["verdict"], s["reasons"] = verdict(s)
        rows.append(s)
        print(f"{row.doc:50s} {s['numeric_facts']:5d} loc={s['located_pct']:5.1f} txt={s['text_match_pct']:5.1f} "
              f"per+{s['period_match']}/-{s['period_mismatch']} scale-{s['scale_mismatch']} "
              f"clean={s['clean_pct']:5.1f} {s['verdict']}", flush=True)
    summary = pd.DataFrame(rows)
    summary.round(1).to_csv(OUT / "summary.csv", index=False, encoding="utf-8")
    print(f"\nUložené: {(OUT / 'summary.csv').relative_to(ROOT)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["render", "analyze"], required=True)
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.stage == "render":
        render_all(args.workers)
    else:
        analyze_all()


if __name__ == "__main__":
    main()
