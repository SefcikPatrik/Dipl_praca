"""Krok 3: rozpoznanie tabuliek na stranách výročnej správy rôznymi metódami.

Metódy:
  surya          - Surya: layout model nájde tabuľky, table-rec model určí riadky/stĺpce/bunky,
                   text buniek prečíta OCR model (beží v .venv, GPU)
  paddle         - PaddleOCR TableRecognitionPipelineV2: tabuľka ako HTML + súradnice buniek
                   (beží v .venv-paddle, GPU)
  pymupdf_lines  - PyMuPDF find_tables podľa čiar v PDF (bez OCR, z textovej vrstvy)
  pymupdf_text   - PyMuPDF find_tables podľa zarovnania textu (bez OCR, z textovej vrstvy)

Strany sa berú z predchádzajúceho porovnania OCR vs. tagy (results/reports/ocr_vs_tags/<dokument>/),
aby sa všetky metódy hodnotili na tých istých stranách vytlačeného PDF (rendered.pdf).

Výstup: results/reports/tables/<dokument>/<metóda>/page_<N>.json
  {"page": N, "seconds": ..., "tables": [{"bbox": [...], "cells": [{"row", "col", "rowspan", "colspan", "text", "bbox"}]}]}
  Súradnice sú v bodoch PDF (rovnaké ako textová vrstva), aby sa dali priamo porovnať.

Spustenie:
    .venv\\Scripts\\python -m reports.table_extract --bank tatra --year 2024 --method surya
    .venv-paddle\\Scripts\\python -m reports.table_extract --bank tatra --year 2024 --method paddle
"""
import argparse
import json
import os
import re
import time
from pathlib import Path

import numpy as np
import pymupdf

ROOT = Path(__file__).resolve().parent.parent
OCR_VS_TAGS = ROOT / "results" / "reports" / "ocr_vs_tags"
OUT_DIR = ROOT / "results" / "reports" / "tables"
DPI = 200
SCALE = DPI / 72   # body PDF -> pixely obrázka


def document_dir(bank: str, year: str) -> Path:
    dirs = sorted(OCR_VS_TAGS.glob(f"{bank}_{year}_*"))
    if not dirs:
        raise SystemExit(f"Najprv spusti: python -m reports.compare_ocr_tags --bank {bank} --year {year}")
    return dirs[-1]


def chosen_pages(doc_dir: Path) -> list[int]:
    summary = next(doc_dir.glob("summary_*.csv"))
    lines = summary.read_text(encoding="utf-8").splitlines()[1:]
    return [int(line.split(",")[0]) for line in lines]


def to_points(bbox, offset=(0, 0)):
    """Pixely obrázka (prípadne výrezu s posunom) -> body PDF."""
    x0, y0, x1, y1 = bbox
    ox, oy = offset
    return [(x0 + ox) / SCALE, (y0 + oy) / SCALE, (x1 + ox) / SCALE, (y1 + oy) / SCALE]


def render(page: pymupdf.Page) -> np.ndarray:
    pix = page.get_pixmap(dpi=DPI)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()


# ---------------------------------------------------------------- PyMuPDF (bez OCR)

class PyMuPDFTables:
    def __init__(self, strategy: str):
        self.strategy = strategy

    def extract(self, page: pymupdf.Page) -> list[dict]:
        tables = []
        for tab in page.find_tables(strategy=self.strategy).tables:
            cells = []
            for r, row in enumerate(tab.rows):
                texts = tab.extract()[r]
                for c, bbox in enumerate(row.cells):
                    if bbox is None:     # bunka zlúčená so susednou
                        continue
                    cells.append({"row": r, "col": c, "rowspan": 1, "colspan": 1,
                                  "text": (texts[c] or "").strip(), "bbox": list(bbox)})
            tables.append({"bbox": list(tab.bbox), "cells": cells})
        return tables


# ---------------------------------------------------------------- Surya

class SuryaTables:
    def __init__(self):
        os.environ.setdefault("DISABLE_TQDM", "true")
        os.environ.setdefault("RECOGNITION_BATCH_SIZE", "32")
        from surya.foundation import FoundationPredictor
        from surya.layout import LayoutPredictor
        from surya.recognition import RecognitionPredictor
        from surya.settings import settings
        from surya.table_rec import TableRecPredictor
        self.layout = LayoutPredictor(FoundationPredictor(checkpoint=settings.LAYOUT_MODEL_CHECKPOINT))
        self.table_rec = TableRecPredictor()
        self.recognizer = RecognitionPredictor(FoundationPredictor())

    def extract(self, page: pymupdf.Page) -> list[dict]:
        from PIL import Image
        img = Image.fromarray(render(page))
        layout = self.layout([img])[0]
        tables = []
        for box in [b for b in layout.bboxes if b.label == "Table"]:
            x0, y0 = int(box.bbox[0]), int(box.bbox[1])
            crop = img.crop([int(v) for v in box.bbox])
            result = self.table_rec([crop])[0]
            cells = result.cells
            # text každej bunky prečítame OCR modelom (math_mode=False: bez LaTeX zápisu)
            texts = self.recognizer([crop], bboxes=[[c.bbox for c in cells]], math_mode=False)[0].text_lines
            tables.append({
                "bbox": to_points(box.bbox),
                "cells": [{"row": c.row_id, "col": c.col_id, "rowspan": c.rowspan or 1, "colspan": c.colspan or 1,
                           "text": re.sub(r"<[^>]+>", "", t.text).strip(), "bbox": to_points(c.bbox, (x0, y0))}
                          for c, t in zip(cells, texts)],
            })
        return tables


# ---------------------------------------------------------------- PaddleOCR

class PaddleTables:
    def __init__(self):
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from paddleocr import TableRecognitionPipelineV2
        self.pipeline = TableRecognitionPipelineV2(
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            # predvolený model nepozná slovenskú diakritiku, PP-OCRv6 áno (lang="sk" v PaddleOCR)
            text_detection_model_name="PP-OCRv6_medium_det", text_recognition_model_name="PP-OCRv6_medium_rec",
        )

    def extract(self, page: pymupdf.Page) -> list[dict]:
        img = render(page)[:, :, ::-1].copy()   # Paddle čaká BGR
        result = self.pipeline.predict(img)[0]
        tables = []
        for tab in result["table_res_list"]:
            # Riadok a stĺpec berieme z HTML. Súradnice buniek (cell_box_list) nie sú v rovnakom poradí
            # ako <td> v HTML a často ich je iný počet (overené na Tatra 2024: 0 % súradníc sedelo s textom),
            # preto ich bunkám nepriraďujeme; vyhodnotenie nájde bunku podľa textu.
            cells = [{**cell, "bbox": None} for cell in html_table_to_cells(tab["pred_html"])]
            raw_boxes = [to_points(list(map(float, b))) for b in tab["cell_box_list"]]
            bbox = [min(b[0] for b in raw_boxes), min(b[1] for b in raw_boxes),
                    max(b[2] for b in raw_boxes), max(b[3] for b in raw_boxes)] if raw_boxes else None
            tables.append({"bbox": bbox, "cells": cells, "html": tab["pred_html"], "cell_boxes_raw": raw_boxes})
        return tables


def html_table_to_cells(html: str) -> list[dict]:
    """HTML tabuľka -> bunky s indexom riadku a stĺpca (rešpektuje rowspan a colspan)."""
    from lxml import html as lxml_html
    root = lxml_html.fromstring(html)
    cells, occupied = [], set()
    for r, tr in enumerate(root.iter("tr")):
        c = 0
        for td in tr:
            if td.tag not in ("td", "th"):
                continue
            while (r, c) in occupied:
                c += 1
            rs, cs = int(td.get("rowspan", 1)), int(td.get("colspan", 1))
            for dr in range(rs):
                for dc in range(cs):
                    occupied.add((r + dr, c + dc))
            cells.append({"row": r, "col": c, "rowspan": rs, "colspan": cs,
                          "text": re.sub(r"\s+", " ", td.text_content()).strip()})
            c += cs
    return cells


METHODS = {
    "surya": SuryaTables,
    "paddle": PaddleTables,
    "pymupdf_lines": lambda: PyMuPDFTables("lines"),
    "pymupdf_text": lambda: PyMuPDFTables("text"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", required=True)
    ap.add_argument("--year", required=True)
    ap.add_argument("--method", required=True, choices=list(METHODS))
    args = ap.parse_args()

    doc_dir = document_dir(args.bank, args.year)
    pdf = pymupdf.open(doc_dir / "rendered.pdf")
    out = OUT_DIR / doc_dir.name / args.method
    out.mkdir(parents=True, exist_ok=True)

    method = METHODS[args.method]()
    for page_no in chosen_pages(doc_dir):
        start = time.perf_counter()
        tables = method.extract(pdf[page_no - 1])
        seconds = time.perf_counter() - start
        (out / f"page_{page_no}.json").write_text(
            json.dumps({"page": page_no, "seconds": seconds, "tables": tables}, ensure_ascii=False, indent=1),
            encoding="utf-8")
        n_cells = sum(len(t["cells"]) for t in tables)
        print(f"{doc_dir.name} {args.method:14s} strana {page_no:4d}: tabuliek {len(tables)}, buniek {n_cells:4d}, "
              f"{seconds:.1f} s", flush=True)


if __name__ == "__main__":
    main()
