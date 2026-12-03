"""Experiment 2: OCR na reálnych skenoch z Centrálneho registra zmlúv.

Ground truth tu nemáme, preto:
  * uložíme texty z každého enginu na porovnanie okom,
  * nájdeme IČO a IBAN a overíme ich kontrolným súčtom. Ak OCR pokazí
    čo i len jednu číslicu, kontrolný súčet nesedí.

Za referenciu berieme všetky validné identifikátory, ktoré našiel aspoň jeden engine.

Spustenie:
    .venv\\Scripts\\python -m ocr.experiment_scans
    .venv-paddle\\Scripts\\python -m ocr.experiment_scans --engines paddleocr_sk
"""
import argparse
import time

import pandas as pd

from ocr.data import scanned_pdf_pages
from ocr.engines import MAIN_VENV_ENGINES, ROOT, create_engines
from ocr.results_io import merge_results
from ocr.validation import find_identifiers

INPUT_DIR = ROOT / "data" / "scans"
OUTPUT_DIR = ROOT / "results" / "scans"


def summarize(df: pd.DataFrame) -> pd.DataFrame:
    """Pre každý engine: koľko z referenčných identifikátorov našiel a koľko nájdených bolo nevalidných."""
    key = ["page", "type", "value"]
    reference = df[df["valid"]].drop_duplicates(key)[key]
    rows = []
    for engine, group in df.groupby("engine"):
        found = group[group["valid"]].drop_duplicates(key)
        rows.append({
            "engine": engine,
            "found_valid": len(found),
            "reference_total": len(reference),
            "invalid": int((~group["valid"]).sum()),
        })
    return pd.DataFrame(rows).sort_values("found_valid", ascending=False).set_index("engine")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", nargs="+", default=MAIN_VENV_ENGINES)
    ap.add_argument("--max-pages", type=int, default=2)
    args = ap.parse_args()

    engines = create_engines(args.engines)
    found = []
    timings = []

    for pdf in sorted(INPUT_DIR.glob("*.pdf")):
        for page_no, img in scanned_pdf_pages(pdf, max_pages=args.max_pages):
            page_id = f"{pdf.stem}_p{page_no}"
            for engine in engines:
                start = time.perf_counter()
                text = engine.read(img)
                seconds = time.perf_counter() - start
                timings.append({"page": page_id, "engine": engine.name, "seconds": seconds})

                text_dir = OUTPUT_DIR / "texts" / engine.name
                text_dir.mkdir(parents=True, exist_ok=True)
                (text_dir / f"{page_id}.txt").write_text(text, encoding="utf-8")
                print(f"{page_id:20s} {engine.name:24s} {seconds:.1f}s", flush=True)

                for item in find_identifiers(text):
                    found.append({"page": page_id, "engine": engine.name, **item})

    names = [e.name for e in engines]
    merge_results(OUTPUT_DIR / "timings.csv", pd.DataFrame(timings), names)
    df = merge_results(OUTPUT_DIR / "identifiers.csv",
                       pd.DataFrame(found, columns=["page", "engine", "type", "value", "valid"]), names)
    summary = summarize(df)
    summary.to_csv(OUTPUT_DIR / "summary.csv", encoding="utf-8")
    print("\n", summary.to_string())


if __name__ == "__main__":
    main()
