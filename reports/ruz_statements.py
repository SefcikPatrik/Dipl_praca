"""Overenie čísel z ESEF výročných správ voči výkazu, ktorý banka podáva samostatne do RÚZ.

Banky podávajú do registra účtovných závierok (RÚZ) okrem závierky aj "Výkaz vybraných údajov":
  VÚ - B        - z individuálnej účtovnej závierky
  VÚ - B kons.  - z konsolidovanej účtovnej závierky (to isté, čo tagujú ESEF správy)
Výkaz je cez API RÚZ dostupný ako PDF príloha (čísla v API ako dáta nie sú, pristupnostDat = "Verejné prílohy").

Postup:
  1. API RÚZ: účtovná jednotka podľa IČO -> závierky -> výkazy -> príloha "VÚ - B kons." -> stiahnuť PDF
  2. z PDF prečítať položky podľa kódu riadku (1., 11., Z, VI, P, B...) - bežné a predchádzajúce obdobie
  3. každé číslo vyhľadať v tagoch ESEF tej istej banky za to isté obdobie (všetky ESEF správy banky,
     teda aj stĺpec "minulý rok" z nasledujúcej správy); porovnáva sa absolútna hodnota v eurách

Výstup: results/reports/ruz_statements/
  statements.csv - položky z výkazov VÚ - B kons.
  comparison.csv - každá položka: hodnota z výkazu, či je v tagoch ESEF a pod akým pojmom
  summary.csv    - podiel nájdených položiek po bankách a rokoch

Spustenie:  .venv\\Scripts\\python -m reports.ruz_statements
"""
import io
import re
import zipfile
from pathlib import Path

import pandas as pd
import pymupdf

from ocr.engines import ROOT
from reports.ruz_api import API, _get, download_attachment, unit_by_ico
from reports.xbrl_checks import esef_documents, load_facts

OUT_DIR = ROOT / "results" / "reports" / "ruz_statements"
PDF_DIR = ROOT / "data" / "ruz_vykazy"
KONS_TEMPLATE = 710          # šablóna "Výkaz vybraných údajov VÚ-B kons. 1-01"

# položky, ktoré porovnávame: (časť výkazu, kód riadku) -> názov
ITEMS = {
    ("I", "1."): "Peňažné prostriedky a ekvivalenty",
    ("I", "3."): "Finančný majetok v reálnej hodnote cez zisk/stratu",
    ("I", "5."): "Finančný majetok v reálnej hodnote cez iný úplný výsledok",
    ("I", "6."): "Finančný majetok v umorovanej hodnote",
    ("I", "11."): "Dlhodobý hmotný majetok",
    ("I", "12."): "Dlhodobý nehmotný majetok",
    ("I", "13."): "Goodwill",
    ("I", "20."): "Finančné záväzky v umorovanej hodnote",
    ("I", "Z"): "Záväzky spolu",
    ("I", "VI"): "Vlastné imanie",
    ("I", "P"): "Záväzky a vlastné imanie spolu",
    ("II", "1"): "Výnosy z poplatkov a provízií",
    ("II", "a."): "Náklady na poplatky a provízie",
    ("II", "2"): "Výnosy z úrokov",
    ("II", "b."): "Náklady na úroky",
    ("II", "h."): "Personálne náklady",
    ("II", "i."): "Odpisy",
    ("II", "j."): "Administratívne náklady",
    ("II", "n."): "Daň z príjmov",
    ("II", "B"): "Zisk alebo strata za obdobie",
}
CODE_RE = re.compile(r"^\s*(\d{1,2}\.?(?: ?[a-c]\.)?|[a-n]\.|\d{1,2}\.?/[a-n]\.|[A-Z]{1,2})\s*$")
NUMBER = r"\(?-?\d{1,3}(?: \d{3})*\)?|-"
VALUES_RE = re.compile(rf"^\s*({NUMBER})\s{{2,}}({NUMBER})\s*$")
ONE_VALUE_RE = re.compile(rf"^\s*({NUMBER})\s*$")


# ---------------------------------------------------------------- 1. API RÚZ

def kons_attachments(ico: str) -> pd.DataFrame:
    """Prílohy výkazov VÚ - B kons. pre IČO: rok -> id prílohy (pri viacerých podaniach posledné)."""
    unit = unit_by_ico(ico)
    rows = []
    for zid in (unit or {}).get("idUctovnychZavierok", []):
        z = _get(f"{API}/uctovna-zavierka", {"id": zid}).json()
        for vid in z.get("idUctovnychVykazov") or []:
            v = _get(f"{API}/uctovny-vykaz", {"id": vid}).json()
            if v.get("idSablony") != KONS_TEMPLATE:
                continue
            for p in v.get("prilohy") or []:
                rows.append({"ico": ico, "year": int(z["obdobieDo"][:4]), "statement_id": vid,
                             "attachment_id": p["id"], "file_name": p["meno"],
                             "updated": v.get("datumPoslednejUpravy")})
    if not rows:
        return pd.DataFrame(columns=["ico", "year", "statement_id", "attachment_id", "file_name", "updated"])
    return pd.DataFrame(rows).sort_values(["year", "updated", "attachment_id"]).drop_duplicates("year", keep="last")


def statement_pdf(bank: str, year: int, attachment_id: int) -> Path:
    """Stiahne prílohu (PDF alebo ZIP s PDF) a vráti cestu k PDF."""
    pdf = PDF_DIR / f"{bank}_{year}_VU-B_kons_{attachment_id}.pdf"
    if pdf.exists():
        return pdf
    raw = download_attachment(attachment_id, PDF_DIR / f"{bank}_{year}_VU-B_kons_{attachment_id}.download")
    data = raw.read_bytes()
    # ZIP môže obsahovať ďalší kontajner (napr. podpisový .asice), PDF hľadáme do hĺbky
    while zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            pdfs = [n for n in names if n.lower().endswith(".pdf")]
            inner = [n for n in names if n.lower().endswith((".zip", ".asice", ".sce"))]
            data = z.read(pdfs[0] if pdfs else inner[0])
    pdf.write_bytes(data)
    raw.unlink()
    return pdf


# ---------------------------------------------------------------- 2. čítanie výkazu

def parse_number(text: str) -> float | None:
    text = text.strip()
    if text == "-":
        return None
    value = float(text.strip("()").replace(" ", ""))
    return -value if text.startswith("(") else value


def parse_statement(pdf: Path) -> pd.DataFrame:
    """Položky výkazu: (časť, kód) -> hodnota za bežné a predchádzajúce obdobie (v tisícoch eur).

    V PDF ide za kódom riadku (napr. "11." alebo "VI") najprv popis a potom riadok s dvoma číslami.
    Na druhej strane časti I sú len kódy a čísla, popisy sú na konci strany - kód preto stačí."""
    text = "\n".join(page.get_text() for page in pymupdf.open(pdf))
    rows, part, code, numbers = [], None, None, []
    for line in text.splitlines():
        if line.startswith("Časť I.") or line.startswith("Časť II.") or line.startswith("Časť III."):
            part = {"Časť I.": "I", "Časť II.": "II", "Časť III.": None}[line.split()[0] + " " + line.split()[1]]
            code, numbers = None, []
            continue
        if part is None:
            continue
        m = CODE_RE.match(line)
        if m:
            code, numbers = m.group(1).replace(" ", ""), []
            # číselné kódy: v časti I s bodkou ("1."), v časti II bez nej ("1"); banky to píšu rôzne
            if re.fullmatch(r"\d+\.?", code):
                code = code.rstrip(".") + ("." if part == "I" else "")
            continue
        if not code:
            continue
        # obe čísla na jednom riadku (VÚB) alebo každé na samostatnom riadku (365.bank)
        v = VALUES_RE.match(line)
        if v:
            numbers = [v.group(1), v.group(2)]
        elif ONE_VALUE_RE.match(line):
            numbers.append(line.strip())
        if len(numbers) == 2:
            rows.append({"part": part, "code": code, "current": parse_number(numbers[0]),
                         "prior": parse_number(numbers[1])})
            code, numbers = None, []
    out = pd.DataFrame(rows, columns=["part", "code", "current", "prior"]).drop_duplicates(["part", "code"])
    out["item"] = [ITEMS.get((p, c)) for p, c in zip(out["part"], out["code"])]
    return out[out["item"].notna()]


# ---------------------------------------------------------------- 3. porovnanie s ESEF

def esef_values(bank: str) -> pd.DataFrame:
    """Číselné fakty bez dimenzií zo všetkých ESEF správ banky (posledné podanie každej správy)."""
    docs = esef_documents()
    docs = docs[docs["bank"] == bank].sort_values("submission_no").drop_duplicates(["year", "report_type"], keep="last")
    frames = []
    for d in docs.itertuples():
        f = load_facts(ROOT / d.organized_path)
        f = f[f["numeric"] & f["value"].notna() & (f["dimensions"] == "")]
        frames.append(f.assign(document=Path(d.organized_path).stem)[["concept", "period", "value", "document"]])
    return pd.concat(frames).drop_duplicates(["concept", "period", "value"]) if frames else pd.DataFrame()


def period_matches(period: str, year: int) -> bool:
    """Stav k 31.12. roku (súvaha) alebo obdobie za celý rok (výsledovka)."""
    return period in (f"{year}-12-31", f"{year}-01-01..{year}-12-31")


def special_levy(f: pd.DataFrame) -> float | None:
    """Osobitný odvod bánk / odvod z podnikania z tagov ESEF: vlastný pojem banky s "Levy" v názve,
    alebo rozdiel "zisk pred daňou a odvodom" - "zisk pred daňou"."""
    own = f[f["concept"].str.contains("Levy", case=False) & ~f["concept"].str.contains("Profit|Paid", case=False)]
    if len(own):
        return own["value"].iloc[0]
    before_levy = f[f["concept"].str.contains("Profit", case=False) & f["concept"].str.contains("Levy", case=False)
                    & f["concept"].str.contains("Before", case=False)]
    before_tax = f[f["concept"] == "ifrs-full:ProfitLossBeforeTax"]
    if len(before_levy) and len(before_tax):
        return before_levy["value"].max() - before_tax["value"].iloc[0]
    return None


def compare(bank: str, year: int, items: pd.DataFrame, facts: pd.DataFrame) -> list[dict]:
    rows = []
    for column, y in (("current", year), ("prior", year - 1)):
        f = facts[[period_matches(p, y) for p in facts["period"]]]
        # rok porovnávame, len ak ESEF obsahuje súvahu k jeho koncu (nie len počiatočné stavy vo výkaze zmien VI)
        if not ((f["concept"] == "ifrs-full:Assets") & (f["period"] == f"{y}-12-31")).any():
            continue
        for r in items.itertuples():
            value = getattr(r, column)
            row = {"bank": bank, "statement_year": year, "column": column, "period_year": y, "code": r.code,
                   "item": r.item, "ruz_value_thousands": value}
            if value is None:
                rows.append(row | {"status": "no_value"})
                continue
            hit = f[(f["value"].abs() - abs(value) * 1000).abs() < 0.5]
            if hit.empty and r.item == "Daň z príjmov":
                # od roku 2024 výkaz VÚ-B zahŕňa do dane aj osobitný odvod z podnikania, ESEF ho má zvlášť
                tax = f[f["concept"] == "ifrs-full:IncomeTaxExpenseContinuingOperations"]
                levy = special_levy(f)
                if len(tax) and levy and abs(tax["value"].iloc[0] + levy - abs(value) * 1000) < 0.5:
                    rows.append(row | {"status": "found_tax_plus_levy",
                                       "esef_concepts": f"IncomeTaxExpenseContinuingOperations {tax['value'].iloc[0] / 1000:.0f}"
                                                        f" + odvod {levy / 1000:.0f}"})
                    continue
            near = f.assign(diff=(f["value"].abs() - abs(value) * 1000).abs()).sort_values("diff").head(1)
            rows.append(row | {
                "status": "found" if len(hit) else "not_found",
                "esef_concepts": " ".join(sorted(set(hit["concept"]))),
                "esef_document": hit["document"].iloc[0] if len(hit) else "",
                "nearest_concept": "" if len(hit) else near["concept"].iloc[0],
                "nearest_value_thousands": None if len(hit) else near["value"].iloc[0] / 1000})
    return rows


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    docs = esef_documents()
    statements, comparison = [], []
    for (bank, ico), g in docs.groupby(["bank", "ico"]):
        facts = esef_values(bank)
        years = set(g["year"]) | {y - 1 for y in g["year"]}          # aj stĺpec "minulý rok"
        attachments = kons_attachments(ico.zfill(8))
        for a in attachments[attachments["year"].isin(years)].itertuples():
            pdf = statement_pdf(bank, a.year, a.attachment_id)
            if not "".join(page.get_text() for page in pymupdf.open(pdf)).strip():
                # naskenovaný výkaz bez textovej vrstvy: bez OCR sa nedá prečítať
                comparison.append({"bank": bank, "statement_year": a.year, "status": "scan_no_text"})
                print(f"{bank} {a.year}: sken bez textu", flush=True)
                continue
            items = parse_statement(pdf)
            statements.append(items.assign(bank=bank, year=a.year, pdf=pdf.relative_to(ROOT).as_posix()))
            rows = compare(bank, a.year, items, facts)
            comparison += rows
            found = sum(r["status"].startswith("found") for r in rows)
            print(f"{bank} {a.year}: položiek {len(items)}, porovnaní {len(rows)}, nájdené v ESEF {found}", flush=True)
    pd.concat(statements).to_csv(OUT_DIR / "statements.csv", index=False, encoding="utf-8")
    c = pd.DataFrame(comparison)
    c.to_csv(OUT_DIR / "comparison.csv", index=False, encoding="utf-8")
    s = (c[~c["status"].isin(["no_value", "scan_no_text"])].groupby(["bank", "period_year"])["status"]
         .agg(compared="size", found=lambda x: x.str.startswith("found").sum()).reset_index())
    s.to_csv(OUT_DIR / "summary.csv", index=False, encoding="utf-8")
    print(s.to_string())


if __name__ == "__main__":
    main()
