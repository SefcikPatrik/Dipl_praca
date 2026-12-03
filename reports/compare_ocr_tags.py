"""Kroky 2 a 3: porovnanie čítania výročnej správy cez OCR a cez XBRL tagy.

Postup pre jeden ESEF dokument:
  1. XHTML vytlačíme cez Chrome (headless) do PDF - tak vznikne "obrazová" podoba správy,
     ktorú vidí čitateľ a ktorú by sme inak skenovali.
  2. Z PDF vyberieme strany s najviac tagovanými číslami (strany nájdeme cez textovú vrstvu PDF).
  3. Každú stranu:
       * prečítame cez OCR (obrázok 300 DPI -> text, aj so súradnicami slov a istotou),
       * necháme PyMuPDF hľadať tabuľky (find_tables) - rozpozná nástroj, že ide o tabuľku?
  4. Pre každé tagované číslo zistíme, či ho OCR prečítalo presne (zobrazený text, napr. "804 516")
     a či leží v oblasti, ktorú PyMuPDF označil ako tabuľku. Tak vieme tagy a OCR zosúladiť
     (koncept + obdobie z tagu, poloha na strane z OCR).

Výstupy v results/reports/ocr_vs_tags/<dokument>/:
  facts_matched.csv  - každé tagované číslo zo zvolených strán: našlo ho OCR? kde? v tabuľke?
  summary.csv        - súhrn po stranách

Spustenie:
    .venv\\Scripts\\python -m reports.compare_ocr_tags --bank tatra --year 2024
    .venv\\Scripts\\python -m reports.compare_ocr_tags --bank vub --year 2022 --engine surya --pages 3
"""
import argparse
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pymupdf
import pytesseract

from ocr.engines import ENGINES, ROOT, TESSERACT_CMD, TesseractOCR, create_engines
from reports.download import MANIFEST
from reports.esef import load_package, parse_facts

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
OUT_DIR = ROOT / "results" / "reports" / "ocr_vs_tags"
MIN_DIGITS = 3   # krátke čísla (napr. "5") by sa v texte našli náhodou, preto ich nehodnotíme


def print_xhtml_to_pdf(package: Path, pdf_path: Path) -> Path:
    """Vytlačí XHTML z ESEF balíka do PDF cez headless Chrome."""
    if pdf_path.exists():
        return pdf_path
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(package) as z:
        z.extractall(tmp)   # XHTML môže odkazovať na obrázky v balíku
        xhtml = next(Path(tmp).rglob("*.xhtml"))
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={pdf_path}", xhtml.as_uri()],
                       check=True, capture_output=True, timeout=900)
    return pdf_path


def number_pattern(display: str) -> re.Pattern:
    """Regex pre zobrazené číslo; medzery medzi skupinami číslic môžu v OCR chýbať alebo byť iné."""
    parts = [re.escape(p) for p in display.split()]
    return re.compile(r"(?<![\d,.])" + r"[\s\u00a0]?".join(parts) + r"(?![\d])")


def page_image(page: pymupdf.Page, dpi=300) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()


def tesseract_words(img: np.ndarray) -> pd.DataFrame:
    """Slová z Tesseractu aj s metadátami: súradnice, istota, číslo bloku/riadku."""
    tess = TesseractOCR()
    data = pytesseract.image_to_data(img, lang="slk", output_type=pytesseract.Output.DATAFRAME,
                                     config=f"--tessdata-dir {tess.tessdata.as_posix()} --psm 3")
    return data[data["text"].notna() & (data["text"].astype(str).str.strip() != "")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", required=True)
    ap.add_argument("--year", required=True)
    ap.add_argument("--engine", default="tesseract_slk_best", choices=list(ENGINES))
    ap.add_argument("--pages", type=int, default=5, help="počet strán s najviac tagovanými číslami")
    args = ap.parse_args()
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

    manifest = pd.read_csv(MANIFEST, dtype=str)
    row = manifest[(manifest.bank == args.bank) & (manifest.year == args.year)
                   & manifest.format.isin(["esef", "esef_nested"])].sort_values("submission_no").iloc[-1]
    package = ROOT / row.organized_path
    out = OUT_DIR / package.stem
    out.mkdir(parents=True, exist_ok=True)

    facts = parse_facts(load_package(package))
    numeric = facts[facts["numeric"] & (facts["display_text"].str.count(r"\d") >= MIN_DIGITS)].copy()
    numeric["pattern"] = numeric["display_text"].map(number_pattern)
    print(f"{package.name}: {len(facts)} faktov, hodnotíme {len(numeric)} čísel s aspoň {MIN_DIGITS} číslicami")

    pdf = pymupdf.open(print_xhtml_to_pdf(package, out / "rendered.pdf"))
    print(f"Vytlačené PDF: {pdf.page_count} strán")

    # strany s najviac tagovanými číslami (podľa textovej vrstvy vytlačeného PDF)
    layer_text = [re.sub(r"\s+", " ", p.get_text()) for p in pdf]
    counts = [sum(1 for pat in numeric["pattern"] if pat.search(t)) for t in layer_text]
    chosen = sorted(np.argsort(counts)[::-1][:args.pages].tolist())

    engine = create_engines([args.engine])[0]
    rows, summary = [], []
    for idx in chosen:
        page = pdf[idx]
        img = page_image(page)
        scale = img.shape[1] / page.rect.width       # body PDF -> pixely obrázka

        ocr_text = engine.read(img)
        ocr_flat = re.sub(r"\s+", " ", ocr_text)
        words = tesseract_words(img) if args.engine.startswith("tesseract") else None

        tables = page.find_tables().tables
        table_boxes = [pymupdf.Rect(t.bbox) for t in tables]

        on_page = numeric[numeric["pattern"].map(lambda pat: bool(pat.search(layer_text[idx])))]
        for fact in on_page.itertuples():
            # poloha čísla na strane podľa textovej vrstvy PDF
            hits = page.search_for(fact.display_text)
            rect = hits[0] if hits else None
            in_table = bool(rect and any(tb.intersects(rect) for tb in table_boxes))
            found = bool(fact.pattern.search(ocr_flat))
            conf = None
            if found and words is not None and rect is not None:
                # istota Tesseractu pre slová, ktoré ležia v oblasti čísla
                x0, y0, x1, y1 = (v * scale for v in rect)
                inside = words[(words.left + words.width / 2).between(x0, x1) & (words.top + words.height / 2).between(y0, y1)]
                conf = round(inside["conf"].mean(), 1) if len(inside) else None
            rows.append({
                "pdf_page": idx + 1, "concept": fact.concept, "period": fact.period, "dimensions": fact.dimensions,
                "display_text": fact.display_text, "value": fact.value,
                "found_by_ocr": found, "ocr_confidence": conf, "in_detected_table": in_table,
                "x0": rect.x0 if rect else None, "y0": rect.y0 if rect else None,
            })
        page_rows = [r for r in rows if r["pdf_page"] == idx + 1]
        recall = np.mean([r["found_by_ocr"] for r in page_rows]) if page_rows else float("nan")
        summary.append({
            "pdf_page": idx + 1, "tagged_numbers": len(page_rows), "found_by_ocr": sum(r["found_by_ocr"] for r in page_rows),
            "ocr_recall": round(recall, 3), "tables_detected": len(tables),
            "numbers_in_detected_tables": sum(r["in_detected_table"] for r in page_rows),
        })
        print(f"  strana {idx + 1:4d}: tagovaných čísel {len(page_rows):3d}, OCR našlo {summary[-1]['found_by_ocr']:3d} "
              f"({recall:.0%}), tabuliek (PyMuPDF) {len(tables)}, čísel v nich {summary[-1]['numbers_in_detected_tables']}")
        (out / f"page_{idx + 1}_{engine.name}.txt").write_text(ocr_text, encoding="utf-8")

    pd.DataFrame(rows).to_csv(out / f"facts_matched_{engine.name}.csv", index=False, encoding="utf-8")
    s = pd.DataFrame(summary)
    s.to_csv(out / f"summary_{engine.name}.csv", index=False, encoding="utf-8")
    total = s["tagged_numbers"].sum()
    print(f"\nSpolu: OCR ({engine.name}) presne prečítalo {s['found_by_ocr'].sum()} z {total} "
          f"tagovaných čísel ({s['found_by_ocr'].sum() / max(total, 1):.1%}); "
          f"v tabuľkách rozpoznaných PyMuPDF: {s['numbers_in_detected_tables'].sum()} z {total}")
    missed = pd.DataFrame(rows)
    missed = missed[~missed["found_by_ocr"]]
    if len(missed):
        print("Príklady čísel, ktoré OCR neprečítalo presne:")
        print(missed[["pdf_page", "display_text", "concept"]].head(8).to_string(index=False))


if __name__ == "__main__":
    main()
