"""Kontroly obsahu výročnej správy, ktoré nepotrebujú XBRL tagy (fungujú pre PDF aj pre text z XHTML).

Vychádzajú z toho, čo banky v opravených podaniach (submission_no > 1) skutočne opravovali:
  * podali správu za iný rok (SZRB 2022: v1 je "Consolidated Annual Report 2021")
  * podali návrh bez audítora (SZRB 2024: v1 "Návrh Konsolidovanej výročnej správy")
  * podali len krátky sprievodný dokument (OTP 2019: v1 má 5 strán)
  * doplnili schválenie rozdelenia zisku valným zhromaždením (Tatra 2019)
  * doplnili povinnú časť (ČSOB 2022: politika rozmanitosti)
  * doplnili naskenovanú stranu (ČSOB 2019)

Kontroly (každá vracia nález alebo nič):
  scanned             - väčšina strán nemá textovú vrstvu (sken) - text treba získať cez OCR
  image_pages         - niektoré strany sú bez textu (obrázok, prázdna strana, vložený sken) - len informácia
  too_short           - menej ako MIN_PAGES strán alebo MIN_TEXT znakov (výročná správa banky má stovky strán)
  year_mismatch       - rok v nadpise / "za rok" / "k 31. decembru" nesedí s obdobím podania v registri
  draft               - na prvých stranách je "návrh" výročnej správy / draft
  no_auditor_report   - chýba správa nezávislého audítora (§ 20 ods. 1 a § 23 zákona o účtovníctve)
  profit_distribution_proposal - je tam len návrh na rozdelenie zisku, nie schválené rozdelenie
  missing_section:*   - chýba povinná časť výročnej správy podľa § 20 zákona č. 431/2002 Z. z.
  ico_missing         - IČO účtovnej jednotky (z registra) sa v texte nenachádza
  esef_expected       - ročná finančná správa za rok >= 2021 podaná len ako PDF (ESEF je povinný pre emitentov)

Spustenie (všetky PDF a ESEF dokumenty, výsledok v results/reports/document_checks.csv):
    .venv\\Scripts\\python -m reports.document_checks
"""
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pandas as pd
import pymupdf

from ocr.engines import ROOT
from reports.entity_check import find_icos

OUTPUT = ROOT / "results" / "reports" / "document_checks.csv"
MIN_PAGES = 20
MIN_CHARS = 30          # strana s menej znakmi textovej vrstvy sa považuje za sken / obrázok
MIN_TEXT = 50_000       # celý dokument: výročná správa banky má státisíce znakov

# Povinný obsah výročnej správy (§ 20 ods. 1, 6, 9 zákona o účtovníctve); stačí, keď sa nájde jeden z výrazov.
# Výrazy sú slovenské aj anglické, lebo časť správ je dvojjazyčná.
SECTIONS = {
    "events_after_period": r"udalost\w*.{0,60}(po (skončení|dátume|dni)|po súvah)|subsequent events|events after the (reporting|balance)",
    "research_development": r"výskum\w* a vývoj|research and development",
    "own_shares": r"vlastn\w+ akci|own shares|treasury shares",
    "profit_distribution": r"rozdelen\w* (zisku|výsledku)|vysporiadan\w* straty|úhrad\w* straty|distribution of (the )?profit",
    "foreign_branch": r"organizačn\w+ zložk\w+ v zahraničí|branch(es)? abroad|zahraničn\w+ pobočk",
    "environment": r"životné prostredie|životné(ho)? prostredi|environment",
    "employees": r"zamestnan|employees",
    "corporate_governance": r"správ\w+ o riadení|kódex\w* (správy|riadenia)|corporate governance",
    "non_financial": r"nefinančn|non-financial|udržateľnost|sustainability",
    "diversity": r"rozmanitos|diverzit|diversity",
}
YEAR_PATTERNS = [
    r"výročn\w+ správ\w*\s+(?:za rok\s+)?(20\d\d)", r"annual report\s+(20\d\d)", r"za rok\s+(20\d\d)",
    r"k 31\.\s*(?:decembr[ui]|12\.)\s*(20\d\d)", r"31 december (20\d\d)", r"(20\d\d)\s+annual report",
]


def pdf_pages(path: Path) -> list[str]:
    with pymupdf.open(path) as doc:
        return [page.get_text() for page in doc]


def clean(text: str) -> str:
    # NFKC rozloží ligatúry ("ﬁ" -> "fi"); niektoré PDF majú rozdelené písmená ("V ÝROČNÁ") - tie nespájame
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text))


def report_year(pages: list[str], first=3) -> int | None:
    """Rok, za ktorý je správa: najčastejší rok v nadpisoch na prvých stranách, inak v celom dokumente."""
    for chunk in (" ".join(pages[:first]), " ".join(pages)):
        text = clean(chunk).lower()
        years = [int(y) for p in YEAR_PATTERNS for y in re.findall(p, text)]
        if years:
            return Counter(years).most_common(1)[0][0]
    return None


def check_pages(pages: list[str], expected_year: int | None = None, expected_ico: str | None = None,
                paginated: bool = True) -> list[dict]:
    issues = []

    def add(check, message):
        issues.append({"check": check, "message": message})

    scanned = [i + 1 for i, p in enumerate(pages) if len(p.strip()) < MIN_CHARS]
    # jednotlivé strany bez textu bývajú obrázky alebo prázdne strany; sken = väčšina strán bez textu
    if pages and len(scanned) >= 0.5 * len(pages):
        add("scanned", f"{len(scanned)} z {len(pages)} strán bez textovej vrstvy - text treba získať cez OCR")
    elif scanned:
        add("image_pages", f"{len(scanned)} z {len(pages)} strán bez textu (napr. {scanned[:5]})")
    chars = sum(len(p) for p in pages)
    if (paginated and len(pages) < MIN_PAGES) or chars < MIN_TEXT:
        add("too_short", f"{len(pages)} strán, {chars} znakov")

    full = clean(" ".join(pages))
    low = full.lower()
    # titulná strana býva obrázok - "začiatok" = prvé dve strany, ktoré majú text
    start = clean(" ".join([p for p in pages if len(p.strip()) >= MIN_CHARS][:2])).lower()

    year = report_year(pages)
    if expected_year and year and year != expected_year:
        add("year_mismatch", f"dokument je za rok {year}, podanie za rok {expected_year}")
    if re.search(r"\bnávrh\w*\s+(konsolidovan\w+\s+|individuáln\w+\s+)?výročn\w+ správ|\bdraft\b", start):
        add("draft", "na prvých stranách je návrh / draft")
    if not re.search(r"správ\w* nezávisl\w+ audítor|independent auditor", low):
        where = " (môže byť v stranách bez textu)" if scanned else ""
        add("no_auditor_report", f"správa nezávislého audítora nenájdená v texte{where}")
    # schválené = "rozdelenie zisku za rok 2019 ... boli schválené valným zhromaždením" alebo "valné zhromaždenie
    # schválilo ... rozdelenie zisku za rok 2019"; "odporučila valnému zhromaždeniu ich schválenie" ešte nie je
    # schválenie a schválenie zisku za minulý rok sa nepočíta
    y = str(expected_year or year)
    # okolie každej zmienky o rozdelení zisku: musí obsahovať "za rok <rok správy>" a schválenie valným
    # zhromaždením v minulom čase ("boli schválené valným zhromaždením", "valné zhromaždenie schválilo")
    approved = False
    for m in re.finditer(r"rozdelen\w* zisku", low):
        window = low[max(0, m.start() - 150): m.end() + 150]
        if f"za rok {y}" in window and re.search(
                r"\b(boli|bol|bola|bolo) schválen\w* valn|\bschválil\w* valn|valn\w* zhromažden\w*[^.]{0,40}\bschválil",
                window):
            approved = True
            break
    if re.search(r"návrh\w* na rozdelenie zisku|návrh\w* na vysporiadanie", low) and not approved:
        add("profit_distribution_proposal", "len návrh na rozdelenie zisku, schválenie valným zhromaždením chýba")
    for name, pattern in SECTIONS.items():
        if not re.search(pattern, low):
            add(f"missing_section:{name}", f"nenájdené: {pattern[:50]}")
    if expected_ico and len(full) > 0 and expected_ico not in find_icos(full):
        add("ico_missing", f"IČO {expected_ico} nenájdené v texte")
    return issues


ESEF_FROM_YEAR = 2021    # ESEF je povinný pre ročné finančné správy emitentov za roky od 2021 (SR využila odklad o rok)


def check_format(row) -> list[dict]:
    """Ročná finančná správa emitenta za rok >= 2021 má byť v ESEF; samotné PDF je kandidát na chybu formátu.
    (Nevieme, či má banka cenné papiere na regulovanom trhu - nález treba overiť.)"""
    if row.report_type == "Ročná finančná správa" and int(row.year) >= ESEF_FROM_YEAR and row.format == "pdf":
        return [{"check": "esef_expected", "message": f"ročná finančná správa za {row.year} podaná ako PDF"}]
    return []


def document_pages(row) -> tuple[list[str], bool]:
    """Strany dokumentu podľa formátu: PDF z textovej vrstvy, ESEF z XHTML (nestránkovaný = jeden blok).
    Vracia (strany, je_stránkovaný)."""
    path = ROOT / row.organized_path
    if row.format == "pdf":
        return pdf_pages(path), True
    if row.format in ("esef", "esef_nested"):
        from reports.esef import load_package, page_containers, text_of
        pkg = load_package(path)
        pages, _ = page_containers(pkg.root)
        return ([text_of(p) for p in pages], True) if pages else ([text_of(pkg.root)], False)
    return [], False


def main():
    from reports.download import MANIFEST
    m = pd.read_csv(MANIFEST, dtype=str)
    m = m[m["organized_path"].notna() & m["format"].isin(["pdf", "esef", "esef_nested"])]
    rows = []
    for row in m.itertuples():
        pages, paginated = document_pages(row)
        issues = check_pages(pages, int(row.year), row.ico.zfill(8), paginated) + check_format(row)
        base = {"document": Path(row.organized_path).stem, "bank": row.bank, "year": row.year,
                "report_type": row.report_type, "format": row.format, "submission_no": row.submission_no,
                "submissions_total": row.submissions_total, "pages": len(pages), "detected_year": report_year(pages)}
        rows += [base | i for i in issues] or [base | {"check": "", "message": ""}]
        print(f"{base['document']:55s} {len(pages):4d} str. {[i['check'] for i in issues if not i['check'].startswith('missing_section')]}",
              flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUTPUT, index=False, encoding="utf-8")
    docs = df.drop_duplicates("document")
    flagged = df[df["check"] != ""].groupby("check")["document"].nunique().sort_values(ascending=False)
    print(f"\nDokumentov: {len(docs)}\nNálezy (počet dokumentov):\n{flagged.to_string()}")


if __name__ == "__main__":
    main()
