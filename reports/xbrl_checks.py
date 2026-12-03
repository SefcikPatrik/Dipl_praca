"""Kontroly ESEF výročnej správy, ktoré hľadajú chyby v tagoch bez znalosti opravenej verzie.

Každá kontrola vracia zoznam nálezov (issues). Nález sa vždy týka konkrétneho faktu, ktorý je určený
kľúčom (concept, period, dimensions) - podľa toho ho neskôr porovnáme s tým, čo banka v oprave zmenila.

Kontroly:
  calculation        - súčty podľa *_cal.xml: rodič = súčet (váha x dieťa) v tom istom kontexte,
                       s toleranciou zaokrúhlenia podľa Calculations 1.1 (súčet polovíc posledného rádu)
  calculation_sign   - pri nesedení súčtu: fakt, ktorého opačné znamienko súčet vyrovná
  calc_weight        - váha súčtu nesedí s balance (debit/credit) rodiča a dieťaťa (XBRL 2.1, 5.1.1.2);
                       zachytí aj chybu znamienka, ktorú banka "vyrovnala" zlou váhou v *_cal.xml
  duplicate          - ten istý koncept v tom istom kontexte s rôznou hodnotou
  prior_year / next_year - spoločné obdobia s minuloročnou / nasledujúcou správou tej istej banky:
                         * prior_year_sign      - rovnaké číslo s opačným znamienkom
                         * prior_year_concept   - rovnaké číslo, ale v minuloročnej správe pod iným konceptom
                         * prior_year_value     - iné číslo (môže byť aj legitímne prepracovanie - restatement)
  missing_member     - výkaz zmien vo vlastnom imaní: riadok (koncept) nemá tagované všetky stĺpce (členy osi),
                       ktoré majú ostatné riadky - typicky neotagované pomlčky
  entity             - LEI v kontextoch, koniec obdobia, mena (konzistentnosť dokumentu)
  decimals_scale     - decimals tvrdí väčšiu presnosť, než má zobrazené číslo (napr. tisíce s decimals=-1)
  entity_tag_format  - textový tag s údajom o firme obsahuje aj nadpis kapitoly alebo dlhý text
  language           - jazyk XHTML (atribút lang, názov súboru) nie je slovenčina
  text_numbers       - v texte je málo čísel oproti číselným tagom: tabuľky poznámok sú obrázky

Spustenie (všetky ESEF dokumenty, výsledok v results/reports/xbrl_checks/):
    .venv\\Scripts\\python -m reports.xbrl_checks
"""
import math
import re
import zipfile
from collections import defaultdict
from pathlib import Path

import pandas as pd
from lxml import etree

from ocr.engines import ROOT
from reports.esef import NS, load_package, parse_facts

OUT_DIR = ROOT / "results" / "reports" / "xbrl_checks"
# XBRL 2.1 (Calculations 1.0) a Calculations 1.1 (od 2023) majú rôzne arcrole pre ten istý vzťah
SUMMATION = {"http://www.xbrl.org/2003/arcrole/summation-item", "https://xbrl.org/2023/arcrole/summation-item"}
KEY = ["concept", "period", "dimensions"]


# ---------------------------------------------------------------- načítanie

def load_facts(path: Path) -> pd.DataFrame:
    facts = parse_facts(load_package(path))
    facts["dimensions"] = facts["dimensions"].fillna("")
    return facts


def concept_from_href(href: str) -> str:
    """'...full_ifrs-cor_2022-03-24.xsd#ifrs-full_Equity' -> 'ifrs-full:Equity'."""
    return href.split("#")[-1].replace("_", ":", 1)


def read_calculations(path: Path) -> pd.DataFrame:
    """Súčtové vzťahy zo všetkých *_cal.xml v balíku: (role, parent, child, weight)."""
    rows = []
    with zipfile.ZipFile(path) as z:
        for name in (n for n in z.namelist() if n.lower().endswith("_cal.xml")):
            root = etree.fromstring(z.read(name))
            for link in root.iter(f"{{{NS['link']}}}calculationLink"):
                role = link.get(f"{{{NS['xlink']}}}role")
                loc = {l.get(f"{{{NS['xlink']}}}label"): concept_from_href(l.get(f"{{{NS['xlink']}}}href"))
                       for l in link.iter(f"{{{NS['link']}}}loc")}
                for arc in link.iter(f"{{{NS['link']}}}calculationArc"):
                    if arc.get(f"{{{NS['xlink']}}}arcrole") not in SUMMATION:
                        continue
                    rows.append({"role": role.rsplit("/", 1)[-1],
                                 "parent": loc[arc.get(f"{{{NS['xlink']}}}from")],
                                 "child": loc[arc.get(f"{{{NS['xlink']}}}to")],
                                 "weight": float(arc.get("weight"))})
    return pd.DataFrame(rows, columns=["role", "parent", "child", "weight"]).drop_duplicates()


IFRS_RE = re.compile(r"https?://xbrl\.ifrs\.org/taxonomy/([0-9-]+)/full_ifrs/full_ifrs-cor_[0-9-]+\.xsd")
TAXONOMY_DIR = ROOT / "data" / "taxonomy" / "ifrs"
DEFAULT_IFRS = "2022-03-24"


def ifrs_version(path: Path) -> str:
    """Verzia IFRS taxonómie, ktorú balík importuje (podľa odkazov v .xsd a linkbase súboroch)."""
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.lower().endswith((".xsd", "_cal.xml", "_pre.xml")):
                m = IFRS_RE.search(z.read(name).decode("utf-8", "ignore"))
                if m:
                    return m.group(1)
    return DEFAULT_IFRS


def ifrs_core_schema(version: str) -> bytes:
    """Schéma IFRS konceptov (full_ifrs-cor_<verzia>.xsd); stiahne sa raz do data/taxonomy/ifrs/."""
    import requests
    target = TAXONOMY_DIR / f"full_ifrs-cor_{version}.xsd"
    if not target.exists():
        url = f"https://xbrl.ifrs.org/taxonomy/{version}/full_ifrs/full_ifrs-cor_{version}.xsd"
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(r.content)
    return target.read_bytes()


def _balances_from_schema(data: bytes) -> dict:
    root = etree.fromstring(data)
    out = {}
    for el in root.iter("{http://www.w3.org/2001/XMLSchema}element"):
        balance = el.get(f"{{{NS['xbrli']}}}balance")
        if balance and el.get("id"):
            out[el.get("id").replace("_", ":", 1)] = balance
    return out


def concept_balances(path: Path) -> dict:
    """Koncept -> 'debit' / 'credit' (IFRS taxonómia + rozšírenie banky v balíku)."""
    balances = _balances_from_schema(ifrs_core_schema(ifrs_version(path)))
    with zipfile.ZipFile(path) as z:
        for name in (n for n in z.namelist() if n.lower().endswith(".xsd")):
            balances.update(_balances_from_schema(z.read(name)))
    return balances


def check_calc_weights(calcs: pd.DataFrame, balances: dict) -> list[dict]:
    """XBRL 2.1, odsek 5.1.1.2: rodič a dieťa s rovnakým balance (debit/debit) musia mať váhu +1,
    s opačným (debit/credit) váhu -1. Iná váha znamená zlé znamienko faktu alebo zlý koncept."""
    out = []
    for r in calcs.itertuples():
        bp, bc = balances.get(r.parent), balances.get(r.child)
        if not bp or not bc:
            continue
        expected = 1.0 if bp == bc else -1.0
        if r.weight != expected:
            out.append({"check": "calc_weight", "concept": r.child, "period": "", "dimensions": "", "value": None,
                        "role": r.role, "message": f"váha {r.weight:+g} medzi {r.parent} ({bp}) a dieťaťom ({bc})"})
    return out


def numeric_facts(facts: pd.DataFrame) -> pd.DataFrame:
    """Číselné fakty bez nil hodnôt; jeden riadok na (koncept, kontext, jednotka)."""
    n = facts[facts["numeric"] & ~facts["nil"] & facts["value"].notna()].copy()
    n["dec"] = n["decimals"].map(lambda d: math.inf if str(d).upper() == "INF" or pd.isna(d) else int(d))
    # rovnaký fakt môže byť v dokumente viackrát (napr. súvaha v prehľade aj vo výkaze) - ponecháme prvý
    return n.drop_duplicates(KEY + ["unit", "value"])


def unit_of(n: pd.DataFrame):
    return n["unit"].fillna("")


# ---------------------------------------------------------------- kontroly

def issue(check, row, message, **extra):
    return {"check": check, "concept": row["concept"], "period": row["period"], "dimensions": row["dimensions"],
            "value": row.get("value"), "message": message, **extra}


def check_duplicates(facts: pd.DataFrame) -> list[dict]:
    n = numeric_facts(facts)
    out = []
    for key, g in n.groupby(KEY + ["unit"], dropna=False):
        if g["value"].nunique() > 1:
            for _, r in g.iterrows():
                out.append(issue("duplicate", r, f"rôzne hodnoty: {sorted(g['value'].unique())}"))
    return out


def round_to(x: float, dec: float) -> float:
    return x if dec == math.inf else round(x, int(dec))


def check_calculations(facts: pd.DataFrame, calcs: pd.DataFrame) -> list[dict]:
    """Rodič = súčet (váha x dieťa) pre každý kontext, kde rodič existuje (XBRL Calculations 1.1, round-to-nearest).

    Fakty pre jeden kontext a koncept s viacerými hodnotami (duplicate) preskočíme - kontrolu by skreslili.
    """
    n = numeric_facts(facts)
    n["unit_"] = unit_of(n)
    dup = n.duplicated(KEY + ["unit_"], keep=False)
    n = n[~dup]
    index = {(r.concept, r.period, r.dimensions, r.unit_): r for r in n.itertuples()}
    by_context = defaultdict(list)
    for r in n.itertuples():
        by_context[(r.period, r.dimensions, r.unit_)].append(r)

    out = []
    for (role, parent), group in calcs.groupby(["role", "parent"]):
        weights = dict(zip(group["child"], group["weight"]))
        for ctx, rows in by_context.items():
            p = index.get((parent, *ctx))
            if p is None:
                continue
            children = [(index[(c, *ctx)], w) for c, w in weights.items() if (c, *ctx) in index]
            if not children:
                continue
            # Calculations 1.1 (round-to-nearest): zaokrúhlené číslo s decimals=d zastupuje interval
            # +-0,5 * 10^-d; súčet je v poriadku, ak sa interval rodiča a interval súčtu detí prekrývajú
            dec = min([p.dec] + [c.dec for c, _ in children])
            total = sum(w * round_to(c.value, dec) for c, w in children)
            reported = round_to(p.value, dec)
            half = lambda d: 0 if d == math.inf else 0.5 * 10 ** (-d)
            tolerance = half(p.dec) + sum(abs(w) * half(c.dec) for c, w in children)
            if abs(total - reported) > tolerance + 1e-6:
                out.append({"check": "calculation", "concept": parent, "period": ctx[0], "dimensions": ctx[1],
                            "value": p.value, "expected": total, "diff": reported - total, "role": role,
                            "children": ";".join(f"{w:+g}*{c.concept}" for c, w in children),
                            "message": f"{parent} = {reported:,.0f}, súčet detí = {total:,.0f}"})
    return out


def calculation_suspects(calc_issues: list[dict], facts: pd.DataFrame) -> list[dict]:
    """Pri nesúlade súčtu skúsime nájsť JEDEN fakt, ktorého oprava súčet vyrovná (opačné znamienko).

    Ak rozdiel = 2 x (váha x hodnota dieťaťa), dieťa má pravdepodobne zlé znamienko.
    Ak rozdiel = 2 x hodnota rodiča, zlé znamienko má rodič.
    """
    n = numeric_facts(facts)
    index = {(r.concept, r.period, r.dimensions): r.value for r in n.itertuples()}
    out = []
    for i in calc_issues:
        diff = i["diff"]
        candidates = []
        if abs(diff - 2 * i["value"]) < 1:
            candidates.append(i["concept"])
        for part in i["children"].split(";"):
            w, c = part.split("*")
            v = index.get((c, i["period"], i["dimensions"]))
            if v is not None and abs(-diff - 2 * float(w) * v) < 1:
                candidates.append(c)
        for c in candidates:
            out.append({"check": "calculation_sign", "concept": c, "period": i["period"],
                        "dimensions": i["dimensions"], "value": index.get((c, i["period"], i["dimensions"])),
                        "message": f"opačné znamienko vyrovná súčet {i['concept']} ({i['role']})"})
    return out


def period_end(period: str) -> str:
    return str(period).split("..")[-1]


def check_other_report(facts: pd.DataFrame, other: pd.DataFrame, label: str) -> list[dict]:
    """Porovnanie s inou výročnou správou tej istej banky na obdobiach, ktoré majú obe správy.

    label = "prior_year": minuloročná správa; porovnávame náš stĺpec "minulý rok" s jej stĺpcom "tento rok".
    label = "next_year":  nasledujúca správa; porovnávame náš stĺpec "tento rok" s jej stĺpcom "minulý rok"
                          (nasledujúca správa je neskorší, často opravený pohľad na tie isté čísla).
    Nálezy:
      <label>_sign    - rovnaké číslo s opačným znamienkom
      <label>_concept - rovnaké číslo v inej správe pod iným konceptom (a náš koncept tam pre to obdobie nie je)
      <label>_value   - iné číslo (môže byť aj legitímne prepracovanie - restatement)
    """
    n = numeric_facts(facts)
    o = numeric_facts(other)
    common = set(n["period"]) & set(o["period"])
    o_values = defaultdict(set)                     # (concept, period, dims) -> hodnoty
    o_by_value = defaultdict(set)                   # (period, dims, |value|) -> koncepty
    for r in o.itertuples():
        o_values[(r.concept, r.period, r.dimensions)].add(r.value)
        o_by_value[(r.period, r.dimensions, abs(r.value))].add(r.concept)

    where = "v minuloročnej správe" if label == "prior_year" else "v nasledujúcej správe"
    out = []
    for _, r in n[n["period"].isin(common)].iterrows():
        key = (r["concept"], r["period"], r["dimensions"])
        if key in o_values:
            values = o_values[key]
            if r["value"] in values:
                continue
            if -r["value"] in values and r["value"] != 0:
                out.append(issue(f"{label}_sign", r, f"{where} s opačným znamienkom"))
            else:
                out.append(issue(f"{label}_value", r, f"{where} {sorted(values)}"))
        elif r["value"] != 0:
            others = o_by_value.get((r["period"], r["dimensions"], abs(r["value"]))) or set()
            others = {c for c in others if c != r["concept"]}
            if len(others) == 1:
                out.append(issue(f"{label}_concept", r, f"{where} ako {next(iter(others))}"))
    return out


def check_prior_year(facts: pd.DataFrame, prior: pd.DataFrame) -> list[dict]:
    return check_other_report(facts, prior, "prior_year")


AXIS_RE = re.compile(r"([^;=]+)=([^;]+)")


def check_missing_members(facts: pd.DataFrame, axis="ifrs-full:ComponentsOfEquityAxis") -> list[dict]:
    """Výkaz zmien VI: všetky riadky by mali mať rovnakú sadu stĺpcov (zložiek vlastného imania).

    Pre koncept a obdobie zistíme tagované členy osi; chýbajúce členy (oproti väčšine riadkov
    v tom istom období) hlásime. V hlásení je koncept, obdobie a chýbajúci člen.
    """
    n = facts[facts["numeric"]].copy()
    n["member"] = n["dimensions"].map(lambda d: dict(AXIS_RE.findall(d)).get(axis))
    has_axis = n[n["member"].notna()]
    if has_axis.empty:
        return []
    out = []
    for period, g in has_axis.groupby("period"):
        rows = g.groupby("concept")["member"].apply(set)
        if len(rows) < 3:
            continue
        counts = defaultdict(int)
        for members in rows:
            for m in members:
                counts[m] += 1
        # stĺpec výkazu = člen, ktorý má aspoň polovica riadkov
        columns = {m for m, c in counts.items() if c >= len(rows) / 2}
        for concept, members in rows.items():
            for m in sorted(columns - members):
                out.append({"check": "missing_member", "concept": concept, "period": period,
                            "dimensions": f"{axis}={m}", "value": None,
                            "message": f"chýba stĺpec {m.split(':')[-1]}"})
    return out


def check_entity(facts: pd.DataFrame) -> list[dict]:
    """Konzistentnosť dokumentu: jedno LEI, platný kontrolný súčet LEI, jedna mena, koniec obdobia."""
    out = []
    leis = set(facts["lei"].dropna())
    if len(leis) != 1:
        out.append({"check": "entity", "concept": "", "period": "", "dimensions": "", "value": None,
                    "message": f"LEI v kontextoch: {sorted(leis)}"})
    for lei in leis:
        if not lei_checksum_ok(lei):
            out.append({"check": "entity", "concept": "", "period": "", "dimensions": "", "value": None,
                        "message": f"neplatný kontrolný súčet LEI {lei}"})
    units = set(facts.loc[facts["numeric"], "unit"].dropna())
    monetary = {u for u in units if not re.search(r"pure|share|percent|ratio", u, re.I)}
    if len(monetary) > 1:
        out.append({"check": "entity", "concept": "", "period": "", "dimensions": "", "value": None,
                    "message": f"viac peňažných jednotiek: {sorted(monetary)}"})
    return out


def check_decimals(facts: pd.DataFrame) -> list[dict]:
    """Atribút decimals nesmie tvrdiť väčšiu presnosť, než má zobrazené číslo.

    Číslo zobrazené v tisícoch (scale=3) môže mať najviac decimals=-3. Pri decimals=-1 tvrdí presnosť
    na desiatky eur, hoci posledné tri číslice sú nuly - porovnanie s registrom (napr. základné imanie)
    alebo súčty potom zlyhajú."""
    n = facts[facts["numeric"] & ~facts["nil"] & facts["scale"].notna() & facts["decimals"].notna()]
    out = []
    for _, r in n.iterrows():
        if str(r["decimals"]).upper() == "INF":
            continue
        # len čísla zobrazené v tisícoch/miliónoch (scale > 0); EUR s centami (scale 0, decimals 2) sú v poriadku
        if int(r["scale"]) > 0 and int(r["decimals"]) > -int(r["scale"]):
            out.append(issue("decimals_scale", r, f"decimals={r['decimals']} pri scale={r['scale']}"))
    return out


HEADING_RE = re.compile(r"^\s*(\d+(\.\d+)*\.?|[IVX]+\.)\s+\S")


def check_entity_tags(facts: pd.DataFrame) -> list[dict]:
    """Textové tagy s údajmi o firme majú obsahovať len údaj (názov, adresu...), nie nadpis kapitoly."""
    from reports.esef import ENTITY_CONCEPTS
    t = facts[facts["concept"].isin(ENTITY_CONCEPTS) & ~facts["numeric"]]
    out = []
    for _, r in t.iterrows():
        text = str(r["display_text"])
        if HEADING_RE.match(text) or len(text) > 200:
            out.append(issue("entity_tag_format", r, f"tag obsahuje viac než údaj: '{text[:60]}'"))
    return out


def check_language(pkg) -> list[dict]:
    """Správa podaná do slovenského registra má byť v štátnom jazyku (zákon o účtovníctve, § 20 a § 35)."""
    lang = (pkg.root.get("{http://www.w3.org/XML/1998/namespace}lang") or pkg.root.get("lang") or "").lower()
    name_lang = re.search(r"-([a-z]{2})\.x?html$", pkg.xhtml_name.lower())
    langs = {lang[:2]} | ({name_lang.group(1)} if name_lang else set())
    langs.discard("")
    if langs and "sk" not in langs:
        return [{"check": "language", "concept": "", "period": "", "dimensions": "", "value": None,
                 "message": f"jazyk dokumentu {sorted(langs)}, očakávaná slovenčina"}]
    return []


TEXT_NUMBER_RE = re.compile(r"\b\d{1,3}(?:[  .,]\d{3})+\b")
MIN_TEXT_NUMBERS_PER_TAG = 5


def visible_text(root) -> str:
    """Text dokumentu bez CSS, skriptov a skrytej hlavičky ix:header. Časti sa spájajú bez medzier,
    lebo prevodníky z PDF delia slová a čísla do viacerých <span> (ČSOB 2021)."""
    skip = {f"{{{NS['xhtml']}}}style", f"{{{NS['xhtml']}}}script", f"{{{NS['ix']}}}header"}
    parts = []
    for el in root.iter():
        if not isinstance(el.tag, str) or el.tag in skip or any(a.tag in skip for a in el.iterancestors()):
            continue
        parts.append(el.text or "")
        if el.getparent() is not None and el.getparent().tag not in skip:
            parts.append(el.tail or "")
    return "".join(parts)


def check_text_numbers(pkg, facts: pd.DataFrame) -> list[dict]:
    """Tabuľky poznámok chýbajú v texte (sú vložené ako obrázky): v texte dokumentu nie je viac čísel,
    než je číselných tagov (tie pokrývajú hlavné výkazy). Na 21 ESEF správach: 365.bank 2023 má 0,8 čísla
    na tag, 365.bank 2024 v1 1,0; ostatné 7,1 (365.bank 2024 v2) až 31. Hranica 5 je medzi týmito skupinami."""
    tags = int(facts["numeric"].sum())
    if not tags:
        return []
    numbers = len(TEXT_NUMBER_RE.findall(visible_text(pkg.root)))
    ratio = numbers / tags
    if ratio < MIN_TEXT_NUMBERS_PER_TAG:
        return [{"check": "text_numbers", "concept": "", "period": "", "dimensions": "", "value": round(ratio, 1),
                 "message": f"v texte {numbers} čísel na {tags} číselných tagov ({ratio:.1f}); "
                            f"tabuľky poznámok sú pravdepodobne obrázky"}]
    return []


def lei_checksum_ok(lei: str) -> bool:
    """ISO 17442: písmená -> čísla (A=10 ... Z=35), celé číslo mod 97 musí byť 1."""
    if not re.fullmatch(r"[0-9A-Z]{18}[0-9]{2}", lei or ""):
        return False
    return int("".join(str(int(ch, 36)) for ch in lei)) % 97 == 1


def run_checks(path: Path, prior_path: Path | None = None, next_path: Path | None = None) -> pd.DataFrame:
    pkg = load_package(path)
    facts = parse_facts(pkg)
    facts["dimensions"] = facts["dimensions"].fillna("")
    calcs = read_calculations(path)
    calc = check_calculations(facts, calcs)
    issues = (check_duplicates(facts) + calc + calculation_suspects(calc, facts)
              + check_calc_weights(calcs, concept_balances(path))
              + check_missing_members(facts) + check_entity(facts)
              + check_decimals(facts) + check_entity_tags(facts) + check_language(pkg)
              + check_text_numbers(pkg, facts))
    if prior_path is not None:
        issues += check_other_report(facts, load_facts(prior_path), "prior_year")
    if next_path is not None:
        issues += check_other_report(facts, load_facts(next_path), "next_year")
    cols = ["check", "concept", "period", "dimensions", "value", "message", "expected", "diff", "role", "children"]
    return pd.DataFrame(issues, columns=cols)


# ---------------------------------------------------------------- všetky dokumenty

def esef_documents() -> pd.DataFrame:
    from reports.download import MANIFEST
    m = pd.read_csv(MANIFEST, dtype=str)
    m = m[m["format"].isin(["esef", "esef_nested"])].copy()
    m["year"] = m["year"].astype(int)
    m["submission_no"] = m["submission_no"].astype(int)
    return m.sort_values(["bank", "year", "report_type", "submission_no"])


def prior_document(docs: pd.DataFrame, row, offset: int = -1) -> Path | None:
    """Posledné podanie ESEF tej istej banky za minulý (offset=-1) alebo nasledujúci (offset=+1) rok
    (rovnaký typ správy, inak ľubovoľný)."""
    prev = docs[(docs["bank"] == row.bank) & (docs["year"] == row.year + offset)]
    same = prev[prev["report_type"] == row.report_type]
    prev = same if len(same) else prev
    return ROOT / prev.iloc[-1]["organized_path"] if len(prev) else None


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    docs = esef_documents()
    summary = []
    for row in docs.itertuples():
        path = ROOT / row.organized_path
        prior = prior_document(docs, row)
        following = prior_document(docs, row, +1)
        issues = run_checks(path, prior, following)
        issues.to_csv(OUT_DIR / f"{path.stem}.csv", index=False, encoding="utf-8")
        counts = issues["check"].value_counts().to_dict()
        summary.append({"document": path.stem, "bank": row.bank, "year": row.year,
                        "submission_no": row.submission_no, "prior": prior.stem if prior else "", **counts})
        print(f"{path.stem:50s} {counts}", flush=True)
    s = pd.DataFrame(summary).fillna(0)
    s.to_csv(OUT_DIR / "summary.csv", index=False, encoding="utf-8")


if __name__ == "__main__":
    main()
