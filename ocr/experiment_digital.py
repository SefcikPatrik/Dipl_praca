"""Experiment 1: OCR na digitálnych PDF, kde poznáme presný text (ground truth).

Každú stranu vyrenderujeme ako obrázok (čistý aj so simulovaným skenom),
spustíme na ňu OCR a výsledok porovnáme s textovou vrstvou PDF.

Spustenie:
    .venv\\Scripts\\python -m ocr.experiment_digital                               # Tesseract, EasyOCR, Surya
    .venv-paddle\\Scripts\\python -m ocr.experiment_digital --engines paddleocr_sk  # PaddleOCR
Výsledky z oboch behov sa zlúčia do results/digital/results_per_page.csv a summary.csv.
"""
import argparse
import time

import cv2
import pandas as pd

from ocr.data import CONDITIONS, digital_pdf_pages, simulate_scan
from ocr.engines import MAIN_VENV_ENGINES, ROOT, create_engines
from ocr.metrics import evaluate, normalize
from ocr.results_io import merge_results

INPUT_DIR = ROOT / "data" / "digital"
OUTPUT_DIR = ROOT / "results" / "digital"


def summarize(df: pd.DataFrame) -> pd.DataFrame:
    # CER počítame ako súčet chýb / súčet znakov cez všetky strany (nie priemer strán)
    summary = df.groupby(["condition", "engine"]).agg(
        pages=("page", "count"), chars=("chars", "sum"), char_errors=("char_errors", "sum"),
        char_errors_no_diacritics=("char_errors_no_diacritics", "sum"),
        wer=("wer", "mean"), bow_f1=("bow_f1", "mean"),
        diacritics_correct=("diacritics_correct", "sum"), diacritics_total=("diacritics_total", "sum"),
        seconds_per_page=("seconds", "mean"),
    )
    summary["cer"] = summary["char_errors"] / summary["chars"]
    summary["cer_no_diacritics"] = summary["char_errors_no_diacritics"] / summary["chars"]
    summary["diacritics_recall"] = summary["diacritics_correct"] / summary["diacritics_total"]
    summary = summary[["pages", "cer", "cer_no_diacritics", "wer", "bow_f1",
                       "diacritics_recall", "seconds_per_page"]]
    # zoradenie: podmienky od najlepšej po najhoršiu, v rámci nich enginy podľa CER
    summary = summary.reset_index()
    summary["condition"] = pd.Categorical(summary["condition"], categories=list(CONDITIONS), ordered=True)
    return summary.sort_values(["condition", "cer"]).set_index(["condition", "engine"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", nargs="+", default=MAIN_VENV_ENGINES)
    ap.add_argument("--max-pages", type=int, default=3)
    args = ap.parse_args()

    engines = create_engines(args.engines)
    rows = []

    for pdf in sorted(INPUT_DIR.glob("*.pdf")):
        for page_no, img, ground_truth in digital_pdf_pages(pdf, max_pages=args.max_pages):
            if len(normalize(ground_truth)) < 200:   # (takmer) prázdne strany preskočíme
                continue
            page_id = f"{pdf.stem}_p{page_no}"
            gt_dir = OUTPUT_DIR / "ground_truth"
            gt_dir.mkdir(parents=True, exist_ok=True)
            (gt_dir / f"{page_id}.txt").write_text(ground_truth, encoding="utf-8")

            for condition in CONDITIONS:
                cond_img = simulate_scan(img, condition, seed=page_no)
                img_dir = OUTPUT_DIR / "images" / condition
                img_dir.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(img_dir / f"{page_id}.png"), cv2.cvtColor(cond_img, cv2.COLOR_RGB2BGR))

                for engine in engines:
                    start = time.perf_counter()
                    text = engine.read(cond_img)
                    seconds = time.perf_counter() - start

                    text_dir = OUTPUT_DIR / "texts" / condition / engine.name
                    text_dir.mkdir(parents=True, exist_ok=True)
                    (text_dir / f"{page_id}.txt").write_text(text, encoding="utf-8")

                    m = evaluate(ground_truth, text)
                    rows.append({"page": page_id, "condition": condition,
                                 "engine": engine.name, "seconds": seconds, **m})
                    print(f"{page_id:20s} {condition:16s} {engine.name:24s} "
                          f"CER={m['cer']:.3f} WER={m['wer']:.3f} {seconds:.1f}s", flush=True)

    df = merge_results(OUTPUT_DIR / "results_per_page.csv", pd.DataFrame(rows),
                       [e.name for e in engines])
    summary = summarize(df)
    summary.to_csv(OUTPUT_DIR / "summary.csv", encoding="utf-8")
    print("\n", summary.round(3).to_string())


if __name__ == "__main__":
    main()
