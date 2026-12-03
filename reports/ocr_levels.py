"""Meranie OCR na štyroch úrovniach proti overenej ground truth z ESEF.

Ground truth: čísla, ktoré prešli kontrolou ESEF (results/reports/esef_quality/<doc>/facts.csv, clean=True),
z posledných podaní bez duplicitných súborov. Pre každé číslo poznáme presnú polohu na strane vytlačeného
PDF (located.pdf), hodnotu, pojem a obdobie.

Enginy (pevná konfigurácia, pozri docs/04_tesseract_konfiguracia.md):
  tesseract_a  - slk best, --psm 3, 300 DPI
  tesseract_b  - eng best, --psm 3, 300 DPI, odstránenie vodorovných čiar a podfarbenia
  surya        - Surya OCR, 300 DPI (+ Surya layout a table_rec pre tabuľky)

Úrovne:
  1. poloha    - OCR vrátilo text na mieste čísla (detected); presnosť polohy = IoU obdĺžnika OCR a tagu
  2. tabuľka   - číslo leží v tabuľke, ktorú metóda našla (len Surya layout; Tesseract tabuľky nehľadá)
  3. hodnota   - prečítané číslice = číslice tagu (bez medzier a znamienka)
  4. riadok/stĺpec - čísla, ktoré metóda dala do jedného riadku/stĺpca, sú naozaj v jednom riadku/stĺpci.
                 Skutočný riadok a stĺpec určujú presné obdĺžniky tagov (rovnaký stred v ose y / rovnaký
                 pravý okraj alebo stred v ose x). Metriky: párová F1 pre riadky a stĺpce,
                 row_ok = metóda dala do riadku presne tie čísla, ktoré v ňom sú (spomedzi nájdených).

Štruktúra (riadky, stĺpce) sa určuje dvoma spôsobmi:
  align        - z výstupu OCR podľa zarovnania: číselné tokeny s rovnakou výškou = riadok,
                 s rovnakým pravým okrajom = stĺpec (funguje pre každý OCR engine)
  surya_table  - Surya layout nájde tabuľky, table_rec určí riadky a stĺpce

Spustenie:
    .venv\\Scripts\\python -m reports.ocr_levels --stage tesseract --workers 10
    .venv\\Scripts\\python -m reports.ocr_levels --stage surya_ocr
    .venv\\Scripts\\python -m reports.ocr_levels --stage surya_tables
    .venv\\Scripts\\python -m reports.ocr_levels --stage analyze
"""
import argparse
import itertools
import json
import re
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np
import pandas as pd
import pymupdf

from ocr.engines import ROOT
from reports.tesseract_study import compact, levenshtein, remove_lines, render, tesseract_data, wilson

QUALITY = ROOT / "results" / "reports" / "esef_quality"
OUT = ROOT / "results" / "reports" / "ocr_levels"
DPI = 300
TABLE_DPI = 200
ROW_TOL = 3.0      # body: rovnaký riadok
COL_TOL = 4.0      # body: rovnaký stĺpec
ENGINES = {
    # názov -> (jazyk, predspracovanie)
    "tesseract_a": ("slk", None),
    "tesseract_b": ("eng", "remove_lines"),
}
NUMBER_PART = re.compile(r"^[(\-−–]?\d[\d.,]*\)?$")
GROUP3 = re.compile(r"^\d{3}([.,]\d+)?\)?$")


# ---------------------------------------------------------------- ground truth

def documents() -> list[str]:
    s = pd.read_csv(QUALITY / "summary.csv")
    return s[s.latest & s.duplicate_of.isna()].doc.tolist()


def load_units() -> pd.DataFrame:
    parts = []
    for doc in documents():
        f = pd.read_csv(QUALITY / doc / "facts.csv", dtype={"display_text": str})
        f = f[f.clean & f.display_text.str.contains(r"\d", na=False)].copy()
        f.insert(0, "doc", doc)
        parts.append(f)
    u = pd.concat(parts, ignore_index=True)
    u["page"] = u.pdf_page.astype(int)
    u["xc"], u["yc"] = (u.x0 + u.x1) / 2, (u.y0 + u.y1) / 2
    u["gold"] = u.display_text.map(compact)
    # to isté číslo tagované viackrát (iný pojem) je na strane jedenkrát: hodnotíme ho raz
    u = u.drop_duplicates(["doc", "page", "x0", "y0", "x1", "y1"]).reset_index(drop=True)
    u.insert(0, "unit_id", range(len(u)))
    return u


def pdf_path(doc: str) -> str:
    return (QUALITY / doc / "located.pdf").as_posix()


# ---------------------------------------------------------------- OCR

def tesseract_page(doc: str, page_no: int, engine: str) -> list[dict]:
    lang, prep = ENGINES[engine]
    page = pymupdf.open(pdf_path(doc))[page_no - 1]
    img = render(page, DPI)
    if prep == "remove_lines":
        img = remove_lines(img)
    start = time.perf_counter()
    words = tesseract_data(img, lang, "best", 3)
    seconds = time.perf_counter() - start
    s = DPI / 72
    return [{"doc": doc, "page": page_no, "text": w.text, "conf": w.conf, "x0": w.left / s, "y0": w.top / s,
             "x1": (w.left + w.width) / s, "y1": (w.top + w.height) / s, "seconds": seconds}
            for w in words.itertuples()]


def run_tesseract(workers: int):
    pages = load_units()[["doc", "page"]].drop_duplicates().itertuples(index=False)
    pages = list(pages)
    for engine in ENGINES:
        target = OUT / f"words_{engine}.csv"
        if target.exists():
            print(f"{engine}: already done")
            continue
        start, rows = time.perf_counter(), []
        with ProcessPoolExecutor(workers) as pool:
            for fut in as_completed([pool.submit(tesseract_page, d, p, engine) for d, p in pages]):
                rows.extend(fut.result())
        pd.DataFrame(rows).to_csv(target, index=False, encoding="utf-8")
        print(f"{engine}: {len(pages)} pages, {time.perf_counter() - start:.0f} s", flush=True)


def run_surya_ocr():
    import os
    from PIL import Image
    os.environ.setdefault("RECOGNITION_BATCH_SIZE", "32")
    os.environ.setdefault("DETECTOR_BATCH_SIZE", "4")
    os.environ.setdefault("DISABLE_TQDM", "true")
    from surya.detection import DetectionPredictor
    from surya.foundation import FoundationPredictor
    from surya.recognition import RecognitionPredictor

    detector, recognizer = DetectionPredictor(), RecognitionPredictor(FoundationPredictor())
    pages = load_units()[["doc", "page"]].drop_duplicates().values.tolist()
    rows = []
    for i, (doc, page_no) in enumerate(pages, 1):
        page = pymupdf.open(pdf_path(doc))[int(page_no) - 1]
        start = time.perf_counter()
        result = recognizer([Image.fromarray(render(page, DPI))], det_predictor=detector, math_mode=False)[0]
        seconds = time.perf_counter() - start
        # Surya má presné len súradnice riadkov; polohu slova odhadneme pomerne podľa poradia znakov
        for line in result.text_lines:
            text = re.sub(r"<[^>]+>", "", line.text).replace("\\ ", " ")
            x0, y0, x1, y1 = (v / (DPI / 72) for v in line.bbox)
            n = max(len(text), 1)
            for m in re.finditer(r"\S+", text):
                rows.append({"doc": doc, "page": page_no, "text": m.group(), "conf": (line.confidence or 0) * 100,
                             "x0": x0 + (x1 - x0) * m.start() / n, "x1": x0 + (x1 - x0) * m.end() / n,
                             "y0": y0, "y1": y1, "seconds": seconds})
        print(f"surya_ocr {i}/{len(pages)}: {doc} p.{page_no}, {seconds:.1f} s", flush=True)
    pd.DataFrame(rows).to_csv(OUT / "words_surya.csv", index=False, encoding="utf-8")


def run_surya_tables():
    import os
    from PIL import Image
    os.environ.setdefault("DISABLE_TQDM", "true")
    from surya.foundation import FoundationPredictor
    from surya.layout import LayoutPredictor
    from surya.settings import settings
    from surya.table_rec import TableRecPredictor

    layout = LayoutPredictor(FoundationPredictor(checkpoint=settings.LAYOUT_MODEL_CHECKPOINT))
    table_rec = TableRecPredictor()
    s = TABLE_DPI / 72
    pages = load_units()[["doc", "page"]].drop_duplicates().values.tolist()
    out = {}
    for i, (doc, page_no) in enumerate(pages, 1):
        page = pymupdf.open(pdf_path(doc))[int(page_no) - 1]
        img = Image.fromarray(render(page, TABLE_DPI))
        start = time.perf_counter()
        tables = []
        for box in [b for b in layout([img])[0].bboxes if b.label == "Table"]:
            bx0, by0 = int(box.bbox[0]), int(box.bbox[1])
            crop = img.crop([int(v) for v in box.bbox])
            cells = table_rec([crop])[0].cells
            tables.append({
                "bbox": [v / s for v in box.bbox],
                "cells": [{"row": c.row_id, "col": c.col_id,
                           "bbox": [(c.bbox[0] + bx0) / s, (c.bbox[1] + by0) / s,
                                    (c.bbox[2] + bx0) / s, (c.bbox[3] + by0) / s]} for c in cells],
            })
        seconds = time.perf_counter() - start
        out[f"{doc}|{page_no}"] = {"seconds": seconds, "tables": tables}
        print(f"surya_tables {i}/{len(pages)}: {doc} p.{page_no}, tables {len(tables)}, {seconds:.1f} s", flush=True)
    (OUT / "tables_surya.json").write_text(json.dumps(out), encoding="utf-8")


# ---------------------------------------------------------------- priradenie OCR k číslam

def match(words: pd.DataFrame, rect) -> tuple[str, list]:
    """Slová OCR prekrývajúce sa s obdĺžnikom čísla -> text a obdĺžnik zjednotenia."""
    x0, y0, x1, y1 = rect
    ix = (np.minimum(words.x1, x1 + 1.5) - np.maximum(words.x0, x0 - 1.5)).clip(lower=0)
    iy = (np.minimum(words.y1, y1 + 1.5) - np.maximum(words.y0, y0 - 1.5)).clip(lower=0)
    inter = ix * iy
    word_area = ((words.x1 - words.x0) * (words.y1 - words.y0)).clip(lower=1e-6)
    unit_area = max((x1 - x0) * (y1 - y0), 1e-6)
    sel = words[(inter / word_area >= 0.3) | (inter / unit_area >= 0.5)].sort_values("x0")
    if sel.empty:
        return "", None
    return " ".join(sel.text.astype(str)), [sel.x0.min(), sel.y0.min(), sel.x1.max(), sel.y1.max()]


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def number_tokens(words: pd.DataFrame) -> pd.DataFrame:
    """Spojí slová OCR do čísel: "2" "272" "663" -> "2 272 663" (skupiny po troch číslach v jednom riadku)."""
    w = words[words.text.astype(str).str.match(NUMBER_PART)].copy()
    w["yc"] = (w.y0 + w.y1) / 2
    w = w.sort_values(["yc", "x0"])
    tokens, cur = [], None
    for r in w.itertuples():
        height = max(r.y1 - r.y0, 1.0)
        if (cur is not None and abs(r.yc - cur["yc"]) < height / 2 and 0 <= r.x0 - cur["x1"] < 0.8 * height
                and GROUP3.match(str(r.text)) and not cur["text"].endswith(")")):
            cur["text"] += " " + str(r.text)
            cur["x1"] = r.x1
            cur["y0"], cur["y1"] = min(cur["y0"], r.y0), max(cur["y1"], r.y1)
            continue
        if cur is not None:
            tokens.append(cur)
        cur = {"text": str(r.text), "x0": r.x0, "y0": r.y0, "x1": r.x1, "y1": r.y1, "yc": r.yc}
    if cur is not None:
        tokens.append(cur)
    return pd.DataFrame(tokens, columns=["text", "x0", "y0", "x1", "y1", "yc"])


def chain_clusters(values: pd.Series, tol: float) -> pd.Series:
    """Zhlukovanie v jednej osi: hodnoty bližšie ako tol k predchádzajúcej patria do toho istého zhluku."""
    order = values.sort_values()
    labels, label, prev = {}, 0, None
    for idx, v in order.items():
        if prev is not None and v - prev >= tol:
            label += 1
        labels[idx] = label
        prev = v
    return pd.Series(labels).reindex(values.index)


def align_structure(units: pd.DataFrame, words: pd.DataFrame) -> pd.DataFrame:
    """Riadok a stĺpec každého čísla podľa zarovnania číselných tokenov OCR na strane."""
    tokens = number_tokens(words)
    if tokens.empty:
        return pd.DataFrame({"row_key": None, "col_key": None, "table_key": None}, index=units.index)
    tokens["row"] = chain_clusters(tokens.yc, ROW_TOL)
    tokens["col"] = chain_clusters(tokens.x1, COL_TOL)
    out = []
    for u in units.itertuples():
        ix = (np.minimum(tokens.x1, u.x1) - np.maximum(tokens.x0, u.x0)).clip(lower=0)
        iy = (np.minimum(tokens.y1, u.y1) - np.maximum(tokens.y0, u.y0)).clip(lower=0)
        inter = ix * iy
        if inter.max() <= 0:
            out.append({"row_key": None, "col_key": None, "table_key": None})
            continue
        t = tokens.loc[inter.idxmax()]
        out.append({"row_key": int(t.row), "col_key": int(t.col), "table_key": 0})
    return pd.DataFrame(out, index=units.index)


def table_structure(units: pd.DataFrame, tables: list[dict]) -> pd.DataFrame:
    """Riadok a stĺpec z buniek Surya table_rec: bunka, v ktorej leží stred čísla."""
    out = []
    for u in units.itertuples():
        hit = None
        for t_idx, t in enumerate(tables):
            for c in t["cells"]:
                b = c["bbox"]
                if b[0] - 1 <= u.xc <= b[2] + 1 and b[1] - 1 <= u.yc <= b[3] + 1:
                    hit = (t_idx, c)
                    break
            if hit:
                break
        in_table = any(t["bbox"][0] - 1 <= u.xc <= t["bbox"][2] + 1 and t["bbox"][1] - 1 <= u.yc <= t["bbox"][3] + 1
                       for t in tables)
        out.append({"row_key": (hit[0], hit[1]["row"]) if hit else None,
                    "col_key": (hit[0], hit[1]["col"]) if hit else None,
                    "table_key": hit[0] if hit else None, "in_table": in_table})
    return pd.DataFrame(out, index=units.index)


# ---------------------------------------------------------------- metriky štruktúry

def missing(key) -> bool:
    return key is None or (isinstance(key, float) and np.isnan(key))


def pair_counts(g: pd.DataFrame, truth, key: str, same_table_only: bool) -> tuple[int, int, int]:
    tp = fp = fn = 0
    for a, b in itertools.combinations(g.itertuples(), 2):
        ka, kb = getattr(a, key), getattr(b, key)
        # štruktúru hodnotíme len medzi číslami, ktoré metóda našla (chýbajúce čísla patria do úrovne 1)
        if missing(ka) or missing(kb):
            continue
        if same_table_only and (missing(a.table_key) or a.table_key != b.table_key):
            continue
        t = truth(a, b)
        p = ka == kb
        tp += t and p
        fp += p and not t
        fn += t and not p
    return tp, fp, fn


def same_row(a, b):
    return abs(a.yc - b.yc) < ROW_TOL


def same_col(a, b):
    return abs(a.x1 - b.x1) < COL_TOL or abs(a.xc - b.xc) < COL_TOL


def f1(tp, fp, fn) -> float:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return 2 * p * r / (p + r) if p + r else 0.0


def row_ok(g: pd.DataFrame) -> pd.Series:
    """Metóda dala do riadku čísla presne tie čísla, ktoré v ňom skutočne sú (spomedzi nájdených čísel)."""
    ok = {}
    found = ~g.row_key.map(missing)
    for u in g.itertuples():
        if missing(u.row_key):
            ok[u.Index] = False
            continue
        truth = set(g.index[found & ((g.yc - u.yc).abs() < ROW_TOL)])
        pred = set(g.index[g.row_key.map(lambda k: k == u.row_key)])
        ok[u.Index] = truth == pred
    return pd.Series(ok)


def period_purity(df: pd.DataFrame) -> float:
    """Nepoužíva sa v súhrne: stĺpec výkazu zmien vo vlastnom imaní legitímne obsahuje viac období."""
    located = df[~df.col_key.map(missing)]
    if located.empty:
        return float("nan")
    ok = sum(Counter(g.period).most_common(1)[0][1]
             for _, g in located.groupby([located.doc, located.page, located.col_key.astype(str)]))
    return ok / len(located)


# ---------------------------------------------------------------- vyhodnotenie

def analyze():
    units = load_units()
    tables = json.loads((OUT / "tables_surya.json").read_text(encoding="utf-8"))
    runs = [("tesseract_a", "align"), ("tesseract_b", "align"), ("surya", "align"), ("surya", "surya_table")]
    words_by_engine = {e: pd.read_csv(OUT / f"words_{e}.csv", dtype={"text": str}).dropna(subset=["text"])
                       for e in {e for e, _ in runs}}
    summary, details = [], []
    for engine, structure in runs:
        words = words_by_engine[engine]
        parts = []
        for (doc, page), g in units.groupby(["doc", "page"]):
            w = words[(words.doc == doc) & (words.page == page)]
            g = g.copy()
            # úrovne 1 a 3: poloha a hodnota
            res = [match(w, (u.x0, u.y0, u.x1, u.y1)) if len(w) else ("", None) for u in g.itertuples()]
            g["pred"] = [r[0] for r in res]
            g["detected"] = [r[1] is not None for r in res]
            g["iou"] = [iou(r[1], (u.x0, u.y0, u.x1, u.y1)) if r[1] else 0.0 for r, u in zip(res, g.itertuples())]
            g["pred_c"] = g.pred.map(compact)
            g["value_ok"] = g.pred_c == g.gold
            g["cer"] = [levenshtein(a, b) / max(len(a), 1) for a, b in zip(g.gold, g.pred_c)]
            # úrovne 2 a 4: tabuľka, riadok a stĺpec
            if structure == "align":
                st = align_structure(g, w) if len(w) else pd.DataFrame(
                    {"row_key": None, "col_key": None, "table_key": None}, index=g.index)
                st["in_table"] = float("nan")
            else:
                st = table_structure(g, tables[f"{doc}|{page}"]["tables"])
            g = g.join(st)
            g["row_ok"] = row_ok(g)
            parts.append(g)
        df = pd.concat(parts)
        df["engine"], df["structure"] = engine, structure
        details.append(df)

        rows_c = np.array([0, 0, 0])
        cols_c = np.array([0, 0, 0])
        for _, g in df.groupby(["doc", "page"]):
            rows_c += pair_counts(g, same_row, "row_key", False)
            cols_c += pair_counts(g, same_col, "col_key", True)
        n = len(df)
        lo, hi = wilson(int(df.value_ok.sum()), n)
        summary.append({
            "engine": engine, "structure": structure, "units": n,
            "L1_detected": df.detected.mean(), "L1_iou_mean": df[df.detected].iou.mean(),
            "L2_in_table": df.in_table.astype(float).mean(),
            "L3_value_exact": df.value_ok.mean(), "L3_ci_low": lo, "L3_ci_high": hi, "L3_cer": df.cer.mean(),
            "L3_value_exact_if_detected": df[df.detected].value_ok.mean(),
            "L4_row_f1": f1(*rows_c), "L4_col_f1": f1(*cols_c),
            "L4_row_ok_if_detected": df[df.detected].row_ok.mean(),
            "all_levels_ok": (df.detected & df.value_ok & df.row_ok).mean(),
        })
        print(f"{engine}/{structure}: done", flush=True)

    s = pd.DataFrame(summary)
    s.to_csv(OUT / "summary.csv", index=False, encoding="utf-8")
    det = pd.concat(details, ignore_index=True)
    keep = ["unit_id", "engine", "structure", "doc", "page", "concept", "period", "display_text", "pred",
            "detected", "iou", "value_ok", "cer", "in_table", "row_key", "col_key", "row_ok"]
    det[keep].to_csv(OUT / "units_results.csv", index=False, encoding="utf-8")
    det["bank"] = det.doc.str.split("_").str[0]
    by_bank = det.groupby(["engine", "structure", "bank"]).agg(
        units=("value_ok", "size"), detected=("detected", "mean"), value_exact=("value_ok", "mean"),
        row_ok=("row_ok", "mean")).reset_index()
    by_bank.to_csv(OUT / "summary_by_bank.csv", index=False, encoding="utf-8")
    print(s.round(3).T.to_string())
    print(by_bank.round(3).to_string(index=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=["tesseract", "surya_ocr", "surya_tables", "analyze"])
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.stage == "tesseract":
        run_tesseract(args.workers)
    elif args.stage == "surya_ocr":
        run_surya_ocr()
    elif args.stage == "surya_tables":
        run_surya_tables()
    else:
        analyze()


if __name__ == "__main__":
    main()
