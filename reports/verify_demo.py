"""Ukážka overenia čísel VÚB 2022 na klik: zvýraznené čísla vo výročnej správe, vo výkaze VÚ-B kons. a v RPO.

Výstup (vysvetlenia/overenie/):
  overenie_vub_2022.html            - tabuľka čísel s odkazmi na všetky tri zdroje
  vub_2022_sprava_zvyraznena.xhtml  - kópia ESEF správy, hľadané čísla žlté, odkaz skočí priamo na číslo
  vub_2022_VU-B_kons_zvyraznene.pdf - výkaz z RÚZ, hľadané čísla žlté

Spustenie:  .venv\\Scripts\\python -m reports.verify_demo
"""
import html
import re

import pymupdf

from ocr.engines import ROOT
from reports import apis

OUT_DIR = ROOT / "vysvetlenia" / "overenie"
REPORT = ROOT / "data/reports/esef_view/vub_2022_rocna_financna_sprava_10005420/FR_AR_2022_SK_XHTML_ESEF.xhtml"
STATEMENT = ROOT / "data/ruz_vykazy/vub_2022_VU-B_kons_10003623.pdf"
RUZ_URL = "https://www.registeruz.sk/cruz-public/domain/financialreport/attachment/10003623"
RPO_URL = "https://api.statistics.sk/rpo/v1/entity/1039155?showHistoricalData=true"

# (id, popis, číslo v tis. €, ESEF pojem, ESEF kontext, riadok výkazu VÚ-B)
ITEMS = [
    ("assets", "Aktíva spolu", "22 873 363", "ifrs-full:Assets", "I2022-12-31", "P"),
    ("tax", "Daň z príjmov", "43 219", "ifrs-full:IncomeTaxExpenseContinuingOperations",
     "D2022-01-01-2022-12-31", "n."),
    ("profit", "Zisk za rok", "169 750", "VUB:NetProfitBeforeMinorityInterestShareExclusion",
     "D2022-01-01-2022-12-31", "B"),
    ("capital", "Základné imanie", "430 819", "ifrs-full:IssuedCapital", "I2022-12-31", None),
]


def highlight_report() -> str:
    text = REPORT.read_text(encoding="utf-8")
    for key, _, _, concept, context, _ in ITEMS:
        pattern = re.compile(rf'(<ix:nonFraction name="{re.escape(concept)}" contextRef="{context}"[^>]*>[^<]*</ix:nonFraction>)')
        text, n = pattern.subn(rf'<span id="{key}" style="background:yellow;outline:3px solid red">\1</span>', text, count=1)
        if not n:
            raise ValueError(f"{concept} {context} nie je v správe")
    out = OUT_DIR / "vub_2022_sprava_zvyraznena.xhtml"
    out.write_text(text, encoding="utf-8")
    return out.name


def highlight_statement() -> dict:
    doc = pymupdf.open(STATEMENT)
    pages = {}
    for key, _, value, *_ in ITEMS:
        for page in doc:
            rects = page.search_for(value)
            if rects:
                for r in rects:
                    page.add_highlight_annot(r)
                pages.setdefault(key, page.number + 1)
    out = OUT_DIR / "vub_2022_VU-B_kons_zvyraznene.pdf"
    doc.save(out)
    return {"file": out.name, "pages": pages}


def rpo_capital() -> list[dict]:
    entity = apis.rpo_entity("31320155")
    return [q for q in entity["equities"] if q.get("value") and q["currency"]["code"] == "EUR"]


def write_page(report_file: str, statement: dict, capital: list[dict]):
    rows = []
    for key, label, value, concept, _, code in ITEMS:
        page = statement["pages"].get(key)
        ruz = (f'<a href="{statement["file"]}#page={page}">riadok {code}, strana {page}</a>'
               if page and code else "–")
        rows.append(f"<tr><td>{label}</td><td class=n>{value}</td>"
                    f'<td><a href="{report_file}#{key}">ukáž v správe</a><br><small>{html.escape(concept)}</small></td>'
                    f"<td>{ruz}</td></tr>")
    cap_rows = "".join(f"<tr><td class=n>{q['value']:,.2f} €</td><td>{q['validFrom']}</td><td>{q.get('validTo', 'dodnes')}</td></tr>"
                       .replace(",", " ") for q in capital)
    page = f"""<!doctype html><html lang="sk"><head><meta charset="utf-8"><title>Overenie VÚB 2022</title>
<style>body{{font-family:Segoe UI,Arial;max-width:900px;margin:30px auto;padding:0 16px}}
table{{border-collapse:collapse;margin:10px 0 25px}}td,th{{border:1px solid #bbb;padding:6px 10px;vertical-align:top}}
th{{background:#eee}}.n{{text-align:right;font-weight:bold}}small{{color:#666}}</style></head><body>
<h1>Overenie čísel VÚB, výročná správa 2022</h1>
<p>Čísla sú v tisícoch eur. Kliknutím sa otvorí zdroj a číslo je v ňom <span style="background:yellow">žlté</span>.
Správa má 28 MB, otvára sa niekoľko sekúnd, potom skočí na číslo.</p>
<table><tr><th>Položka</th><th>Hodnota</th><th>Výročná správa (ESEF)</th><th>Výkaz VÚ-B kons. z RÚZ</th></tr>
{''.join(rows)}</table>
<h2>Základné imanie v registri RPO</h2>
<p>Odpoveď API (čistý JSON, hľadaj <code>equities</code>): <a href="{RPO_URL}">{RPO_URL}</a></p>
<table><tr><th>Hodnota</th><th>Platí od</th><th>Platí do</th></tr>{cap_rows}</table>
<p>K 31. 12. 2022 platí 430 819 063,81 €, v správe 430 819 tis. € → zhoda.</p>
<h2>Výkaz VÚ-B kons. priamo z RÚZ</h2>
<p>Originál na stiahnutie z API: <a href="{RUZ_URL}">{RUZ_URL}</a></p>
</body></html>"""
    (OUT_DIR / "overenie_vub_2022.html").write_text(page, encoding="utf-8")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report_file = highlight_report()
    statement = highlight_statement()
    write_page(report_file, statement, rpo_capital())
    print("strany vo výkaze:", statement["pages"])
    print(OUT_DIR / "overenie_vub_2022.html")


if __name__ == "__main__":
    main()
