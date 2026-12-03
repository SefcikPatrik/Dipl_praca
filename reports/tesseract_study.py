"""Rozšírená štúdia: prečo Tesseract zle číta čísla v tabuľkách výročných správ.

Metodika
--------
Dáta: všetky ESEF dokumenty (pre každú banku, rok a typ správy posledné podanie, bez duplikátov).
XHTML sa vytlačí cez Chrome do PDF. Z každého PDF sa vyberie --pages strán s najviac tagovanými číslami.

Jednotka hodnotenia = jedno tagované číslo (aspoň 3 číslice), ktoré je na strane práve raz.
  * správna hodnota: zobrazený text z XBRL tagu (napr. "187 166")
  * poloha: obdĺžnik čísla v textovej vrstve vytlačeného PDF
  * typografia (z textovej vrstvy): písmo, veľkosť, tučné, záporné (zátvorka/mínus pred číslom)

Predikcia OCR pre jednotku = slová OCR, ktoré sa prekrývajú s polohou čísla (nie "niekde na strane"),
zoradené zľava doprava. Porovnanie po odstránení medzier a znamienka na okrajoch:
  exact          - presná zhoda (všetky číslice aj nič navyše)
  digits_equal   - zhodné číslice, ale navyše iný znak (napr. "241 7/63")
  cer            - Levenshteinova vzdialenosť / dĺžka správneho textu (znaková chybovosť)
  error_type     - correct / missing / extra_symbols / substitution / extra_digits / missing_digits

Konfigurácie (každá sa spustí na rovnakých stranách a jednotkách):
  base           - slk best, --psm 3, 300 DPI (pôvodné nastavenie)
  psm4/psm6/psm11- iná segmentácia strany (stĺpce / jeden blok / riedky text)
  dpi150/200/400 - iné rozlíšenie obrázka
  otsu           - binarizácia (Otsu) pred OCR
  remove_lines   - odstránenie vodorovných čiar a svetlého podfarbenia z obrázka (praktická oprava, aj pre skeny)
  no_background  - diagnostika: strana vykreslená bez rastrových obrázkov (podfarbenie a čiary v 365.bank
                   sú obrázok pod textom); ukáže, koľko chýb spôsobuje pozadie
  standard, eng  - rýchlejší slovenský model / anglický model
  crop           - každé číslo samostatne vystrihnuté (--psm 7) = čisté rozpoznanie bez segmentácie strany
  crop_digits    - ako crop, ale povolené len číslice a znamienka (whitelist)
  surya          - Surya (GPU) pre porovnanie, slová so súradnicami

Rozdiel base vs. crop rozdelí chyby na:
  segmentačné  - na celej strane zle, samostatne vystrihnuté správne (chyba rozloženia strany)
  rozpoznávacie - zle aj samostatne (chyba samotného rozpoznania znakov)

Výstupy: results/reports/tesseract_study/
  units.csv, predictions_<config>.csv, results.csv, summary_*.csv

Spustenie:
    .venv\\Scripts\\python -m reports.tesseract_study --stage prepare
    .venv\\Scripts\\python -m reports.tesseract_study --stage tesseract --workers 10
    .venv\\Scripts\\python -m reports.tesseract_study --stage surya
    .venv\\Scripts\\python -m reports.tesseract_study --stage analyze
"""
import argparse
import hashlib
import math
import re
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
import pymupdf

from ocr.engines import ROOT, TESSERACT_CMD
from reports.compare_ocr_tags import MIN_DIGITS, number_pattern, print_xhtml_to_pdf
from reports.compare_ocr_tags import OUT_DIR as OCR_VS_TAGS
from reports.download import MANIFEST
from reports.esef import load_package, parse_facts
from reports.table_eval import find_units

OUT = ROOT / "results" / "reports" / "tesseract_study"
TESSDATA = ROOT / "tessdata"
SIGN_CHARS = "()-−–—"
CROP_HEIGHT_PX = 40

# názov -> (jazyk, model, psm, dpi, predspracovanie, režim)
CONFIGS = {
    "base": ("slk", "best", 3, 300, None, "page"),
    "psm4": ("slk", "best", 4, 300, None, "page"),
    "psm6": ("slk", "best", 6, 300, None, "page"),
    "psm11": ("slk", "best", 11, 300, None, "page"),
    "dpi150": ("slk", "best", 3, 150, None, "page"),
    "dpi200": ("slk", "best", 3, 200, None, "page"),
    "dpi400": ("slk", "best", 3, 400, None, "page"),
    "otsu": ("slk", "best", 3, 300, "otsu", "page"),
    "remove_lines": ("slk", "best", 3, 300, "remove_lines", "page"),
    "no_background": ("slk", "best", 3, 300, "no_images", "page"),
    "standard": ("slk", "standard", 3, 300, None, "page"),
    "eng": ("eng", "best", 3, 300, None, "page"),
    # kombinácie najlepších samostatných zmien (výber pevnej konfigurácie)
    "eng_dpi200": ("eng", "best", 3, 200, None, "page"),
    "eng_remove_lines": ("eng", "best", 3, 300, "remove_lines", "page"),
    "dpi200_remove_lines": ("slk", "best", 3, 200, "remove_lines", "page"),
    "eng_dpi200_remove_lines": ("eng", "best", 3, 200, "remove_lines", "page"),
    "crop": ("slk", "best", 7, 300, None, "crop"),
    "crop_digits": ("slk", "best", 7, 300, None, "crop_digits"),
}


# ---------------------------------------------------------------- príprava jednotiek

def select_documents() -> pd.DataFrame:
    """Posledné podanie pre každú banku, rok a typ správy; duplicitné XHTML vynecháme."""
    m = pd.read_csv(MANIFEST, dtype=str)
    m = m[m.format.isin(["esef", "esef_nested"])].copy()
    m["submission_no"] = m["submission_no"].astype(int)
    m = m.sort_values(["bank", "year", "report_type", "submission_no", "report_id"])
    m = m.groupby(["bank", "year", "report_type"]).tail(1)
    seen, keep = set(), []
    for row in m.itertuples():
        with zipfile.ZipFile(ROOT / row.organized_path) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".xhtml"))
            digest = hashlib.sha256(z.read(name)).hexdigest()
        keep.append(digest not in seen)
        seen.add(digest)
    return m[keep]


def typography(page: pymupdf.Page, rect: pymupdf.Rect, spans: list) -> dict:
    """Písmo, veľkosť a tučnosť čísla podľa textovej vrstvy PDF; znamienko podľa okolia."""
    hit = None
    for s in spans:
        r = pymupdf.Rect(s["bbox"])
        if r.intersects(rect) and (r & rect).get_area() > 0.3 * rect.get_area():
            hit = s
            break
    # text tesne naľavo od čísla: "(" alebo mínus znamená záporné číslo (znamienko nie je súčasť tagu)
    left = page.get_textbox(pymupdf.Rect(rect.x0 - 8, rect.y0, rect.x0 + 0.5, rect.y1))
    return {
        "font": hit["font"] if hit else None,
        "font_size": round(hit["size"], 1) if hit else None,
        "bold": bool(hit and (hit["flags"] & 16 or "bold" in hit["font"].lower())),
        "negative": bool(re.search(r"[(\-−–]\s*$", left)),
        "height_pt": round(rect.height, 1),
    }


def prepare(pages_per_doc: int):
    OUT.mkdir(parents=True, exist_ok=True)
    docs = select_documents()
    print(f"Documents: {len(docs)}")
    all_units = []
    for row in docs.itertuples():
        package = ROOT / row.organized_path
        start = time.perf_counter()
        pdf_path = print_xhtml_to_pdf(package, OCR_VS_TAGS / package.stem / "rendered.pdf")
        facts = parse_facts(load_package(package))
        numeric = facts[facts["numeric"] & (facts["display_text"].str.count(r"\d") >= MIN_DIGITS)].copy()
        patterns = [number_pattern(d) for d in numeric["display_text"].unique()]

        pdf = pymupdf.open(pdf_path)
        layer = [re.sub(r"\s+", " ", p.get_text()) for p in pdf]
        counts = [sum(1 for pat in patterns if pat.search(t)) for t in layer]
        chosen = sorted(np.argsort(counts)[::-1][:pages_per_doc].tolist())

        n = 0
        for idx in chosen:
            page = pdf[idx]
            units = find_units(page, numeric)
            if units.empty:
                continue
            spans = [s for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]
            typo = pd.DataFrame([typography(page, pymupdf.Rect(u.x0, u.y0, u.x1, u.y1), spans)
                                 for u in units.itertuples()])
            units = pd.concat([units.reset_index(drop=True), typo], axis=1)
            units.insert(0, "page", idx + 1)
            units.insert(0, "pdf_path", pdf_path.relative_to(ROOT).as_posix())
            units.insert(0, "doc", package.stem)
            units.insert(1, "bank", row.bank)
            all_units.append(units)
            n += len(units)
        print(f"  {package.stem}: {pdf.page_count} pages, chosen {[i + 1 for i in chosen]}, "
              f"units {n}, {time.perf_counter() - start:.0f} s", flush=True)

    df = pd.concat(all_units, ignore_index=True)
    df.insert(0, "unit_id", range(len(df)))
    df.to_csv(OUT / "units.csv", index=False, encoding="utf-8")
    print(f"Units total: {len(df)} on {df.groupby(['doc', 'page']).ngroups} pages")


def line_gap(gray: np.ndarray, x0: int, x1: int, top: float, bottom: float, bg: float, scale: float,
             max_pt: float = 4.0) -> float | None:
    """Vzdialenosť (v bodoch) od riadku textu k najbližšej vodorovnej čiare nad ním alebo pod ním.

    Hľadáme z pixelov, lebo čiary môžu byť vektorové aj súčasťou obrázka pod textom (365.bank).
    Čiara = riadok pixelov, kde aspoň 30 % bodov je výrazne tmavších ako pozadie (aj bodkovaná čiara).
    """
    limit = int(max_pt * scale)
    gaps = []
    for start, step in ((int(bottom), 1), (int(top), -1)):
        for d in range(limit):
            y = start + step * d
            if not 0 <= y < gray.shape[0]:
                break
            if (gray[y, x0:x1] < bg - 60).mean() >= 0.3:
                gaps.append(d / scale)
                break
    return round(min(gaps), 2) if gaps else None


def visual_features():
    """Doplní k jednotkám vizuálne vlastnosti, ktoré môžu OCR rušiť (bez opakovania OCR).

      bg_gray        - jas pozadia pod číslom (medián pixelov, 255 = biela); sivé podfarbenie stĺpca < 240
      text_gray      - jas písma (5. percentil pixelov); sivý text > 80
      contrast       - bg_gray - text_gray
      italic         - kurzíva podľa textovej vrstvy PDF
      line_gap_pt    - vzdialenosť k najbližšej vodorovnej čiare (napr. bodkované oddeľovače riadkov)
    """
    units = pd.read_csv(OUT / "units.csv")
    feats = []
    for (pdf_path, page_no), g in units.groupby(["pdf_path", "page"]):
        page = pymupdf.open(ROOT / pdf_path)[int(page_no) - 1]
        gray = render(page, 300).mean(axis=2)
        scale = 300 / 72
        spans = [s for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]
        for u in g.itertuples():
            rect = pymupdf.Rect(u.x0, u.y0, u.x1, u.y1)
            x0, x1 = int(u.x0 * scale), int(u.x1 * scale) + 1
            px = gray[int(u.y0 * scale):int(u.y1 * scale) + 1, x0:x1]
            span = next((s for s in spans if pymupdf.Rect(s["bbox"]).intersects(rect)
                         and (pymupdf.Rect(s["bbox"]) & rect).get_area() > 0.3 * rect.get_area()), None)
            bg, fg = float(np.median(px)), float(np.percentile(px, 5))
            feats.append({"unit_id": u.unit_id, "bg_gray": round(bg), "text_gray": round(fg),
                          "contrast": round(bg - fg), "italic": bool(span and span["flags"] & 2),
                          "line_gap_pt": line_gap(gray, x0, x1, u.y0 * scale, u.y1 * scale, bg, scale)})
    feats = pd.DataFrame(feats)
    units = units.drop(columns=[c for c in feats.columns if c != "unit_id" and c in units.columns])
    units.merge(feats, on="unit_id").to_csv(OUT / "units.csv", index=False, encoding="utf-8")
    print(feats.describe().round(1).to_string())


# ---------------------------------------------------------------- OCR

def render(page: pymupdf.Page, dpi: int) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()


def remove_lines(img: np.ndarray, window: int = 300, fill: float = 0.5, bleach: int = 200) -> np.ndarray:
    """Odstráni vodorovné čiary (aj bodkované) a svetlé podfarbenie.

    Čiara = riadok pixelov, kde v okne `window` px je aspoň `fill` tmavých bodov; text takú hustotu nemá.
    Pixely svetlejšie ako `bleach` (sivé podfarbenie stĺpca) sa vybielia.
    """
    import cv2
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    ink = (gray < bleach).astype(np.float32)
    rows = cv2.dilate((cv2.blur(ink, (window, 1)) >= fill).astype(np.uint8), np.ones((1, window // 2), np.uint8))
    out = gray.copy()
    out[(rows > 0) & (ink > 0)] = 255
    out[out > bleach] = 255
    return out


def match_words(words: pd.DataFrame, rect) -> tuple[str, float]:
    """Slová OCR prekrývajúce sa s polohou čísla (súradnice v bodoch PDF) -> text a priemerná istota."""
    x0, y0, x1, y1 = rect
    ix0 = np.maximum(words.x0, x0 - 1.5)
    iy0 = np.maximum(words.y0, y0 - 1.5)
    ix1 = np.minimum(words.x1, x1 + 1.5)
    iy1 = np.minimum(words.y1, y1 + 1.5)
    inter = (ix1 - ix0).clip(lower=0) * (iy1 - iy0).clip(lower=0)
    word_area = ((words.x1 - words.x0) * (words.y1 - words.y0)).clip(lower=1e-6)
    unit_area = max((x1 - x0) * (y1 - y0), 1e-6)
    sel = words[(inter / word_area >= 0.3) | (inter / unit_area >= 0.5)].sort_values("x0")
    if sel.empty:
        return "", float("nan")
    return " ".join(sel.text.astype(str)), float(sel.conf.mean())


def tesseract_data(img: np.ndarray, lang: str, model: str, psm: int, extra: str = "") -> pd.DataFrame:
    import pytesseract
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
    config = f"--tessdata-dir {(TESSDATA / model).as_posix()} --psm {psm} {extra}".strip()
    # Output.DICT, nie DATAFRAME: DataFrame by slová ako "166" prečítal ako číslo 166.0
    data = pd.DataFrame(pytesseract.image_to_data(img, lang=lang, config=config,
                                                  output_type=pytesseract.Output.DICT))
    data["text"] = data.text.astype(str)
    data["conf"] = pd.to_numeric(data.conf, errors="coerce")
    return data[data.text.str.strip() != ""]


def run_page(pdf_path: str, page_no: int, units: list[dict], config: str) -> list[dict]:
    """Jedna strana, jedna konfigurácia Tesseractu (beží v samostatnom procese)."""
    import cv2
    lang, model, psm, dpi, prep, mode = CONFIGS[config]
    page = pymupdf.open(ROOT / pdf_path)[page_no - 1]
    if prep == "no_images":
        # obrázky na strane prekryjeme redakciou, ktorá odstráni len obrázky (text a vektorová grafika ostanú)
        for info in page.get_image_info():
            page.add_redact_annot(info["bbox"])
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_NONE)
    img = render(page, dpi)
    scale = dpi / 72
    if prep == "remove_lines":
        img = remove_lines(img)
    if prep == "otsu":
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
        img = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]

    out = []
    if mode == "page":
        start = time.perf_counter()
        words = tesseract_data(img, lang, model, psm)
        seconds = time.perf_counter() - start
        words = words.assign(x0=words.left / scale, y0=words.top / scale,
                             x1=(words.left + words.width) / scale, y1=(words.top + words.height) / scale)
        for u in units:
            text, conf = match_words(words, (u["x0"], u["y0"], u["x1"], u["y1"]))
            out.append({"unit_id": u["unit_id"], "pred": text, "conf": conf, "page_seconds": seconds})
    else:
        # každé číslo samostatne: výrez sa vykreslí priamo z PDF v takom rozlíšení,
        # aby bolo číslo vysoké CROP_HEIGHT_PX (ideálna veľkosť pre Tesseract, bez vplyvu rozloženia strany)
        extra = "-c tessedit_char_whitelist=0123456789()-" if mode == "crop_digits" else ""
        pad = 2   # body okolo čísla
        for u in units:
            clip = pymupdf.Rect(u["x0"] - pad, u["y0"] - pad, u["x1"] + pad, u["y1"] + pad)
            crop_dpi = CROP_HEIGHT_PX / max(u["y1"] - u["y0"], 1) * 72
            pix = page.get_pixmap(dpi=int(crop_dpi), clip=clip)
            crop = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()
            crop = cv2.copyMakeBorder(crop, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(255, 255, 255))
            words = tesseract_data(crop, lang, model, psm, extra)
            text = " ".join(words.sort_values("left").text.astype(str)) if len(words) else ""
            conf = float(words.conf.mean()) if len(words) else float("nan")
            out.append({"unit_id": u["unit_id"], "pred": text, "conf": conf, "page_seconds": float("nan")})
    return out


def run_tesseract(configs: list[str], workers: int):
    units = pd.read_csv(OUT / "units.csv")
    for config in configs:
        target = OUT / f"predictions_{config}.csv"
        if target.exists():
            print(f"{config}: already done")
            continue
        start = time.perf_counter()
        tasks = [(pdf_path, int(page), g[["unit_id", "x0", "y0", "x1", "y1"]].to_dict("records"), config)
                 for (pdf_path, page), g in units.groupby(["pdf_path", "page"])]
        rows = []
        with ProcessPoolExecutor(workers) as pool:
            for fut in as_completed([pool.submit(run_page, *t) for t in tasks]):
                rows.extend(fut.result())
        pd.DataFrame(rows).sort_values("unit_id").to_csv(target, index=False, encoding="utf-8")
        print(f"{config}: {len(tasks)} pages, {time.perf_counter() - start:.0f} s", flush=True)


def run_surya():
    import os
    from PIL import Image
    os.environ.setdefault("RECOGNITION_BATCH_SIZE", "32")
    os.environ.setdefault("DETECTOR_BATCH_SIZE", "4")
    os.environ.setdefault("DISABLE_TQDM", "true")
    from surya.detection import DetectionPredictor
    from surya.foundation import FoundationPredictor
    from surya.recognition import RecognitionPredictor

    target = OUT / "predictions_surya.csv"
    units = pd.read_csv(OUT / "units.csv")
    detector, recognizer = DetectionPredictor(), RecognitionPredictor(FoundationPredictor())
    dpi, rows = 300, []
    groups = list(units.groupby(["pdf_path", "page"]))
    for i, ((pdf_path, page_no), g) in enumerate(groups, 1):
        page = pymupdf.open(ROOT / pdf_path)[int(page_no) - 1]
        start = time.perf_counter()
        result = recognizer([Image.fromarray(render(page, dpi))], det_predictor=detector,
                            math_mode=False)[0]
        seconds = time.perf_counter() - start
        # Surya 0.17 má presné len súradnice riadkov (slová a znaky majú zdegenerované boxy) a riadok
        # niekedy spojí čísla zo susedných stĺpcov ("(143 116) (134 094)"). Polohu slova v riadku preto
        # odhadneme pomerne podľa poradia znakov v texte riadku.
        words = []
        for line in result.text_lines:
            text = re.sub(r"<[^>]+>", "", line.text).replace("\\ ", " ")
            x0, y0, x1, y1 = (v / (dpi / 72) for v in line.bbox)
            n = max(len(text), 1)
            for m in re.finditer(r"\S+", text):
                words.append({"text": m.group(), "x0": x0 + (x1 - x0) * m.start() / n,
                              "x1": x0 + (x1 - x0) * m.end() / n, "y0": y0, "y1": y1,
                              "conf": (line.confidence or 0) * 100})
        words = pd.DataFrame(words)
        for u in g.itertuples():
            text, conf = match_words(words, (u.x0, u.y0, u.x1, u.y1)) if len(words) else ("", float("nan"))
            rows.append({"unit_id": u.unit_id, "pred": text, "conf": conf, "page_seconds": seconds})
        print(f"surya {i}/{len(groups)}: {Path(pdf_path).parent.name} p.{page_no}, {seconds:.1f} s", flush=True)
    pd.DataFrame(rows).sort_values("unit_id").to_csv(target, index=False, encoding="utf-8")


# ---------------------------------------------------------------- vyhodnotenie

def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def compact(text) -> str:
    text = "" if pd.isna(text) else str(text)
    return re.sub(r"\s", "", text).strip(SIGN_CHARS)


def classify(gold: str, pred: str) -> str:
    if not pred:
        return "missing"
    if pred == gold:
        return "correct"
    gd, pd_ = re.sub(r"\D", "", gold), re.sub(r"\D", "", pred)
    if gd == pd_:
        return "extra_symbols"
    if len(pd_) == len(gd):
        return "substitution"
    return "extra_digits" if len(pd_) > len(gd) else "missing_digits"


def wilson(k: int, n: int, z=1.96) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def analyze():
    units = pd.read_csv(OUT / "units.csv")
    units["gold"] = units.display_text.map(compact)
    units["n_digits"] = units.gold.str.count(r"\d")
    # záporné číslo spoľahlivo podľa tagu (sign="-"); zátvorka v PDF býva vzdialená od čísla
    units["negative"] = units.value < 0
    frames = []
    for f in sorted(OUT.glob("predictions_*.csv")):
        p = pd.read_csv(f).merge(units, on="unit_id")
        p["config"] = f.stem.removeprefix("predictions_")
        p["pred_c"] = p.pred.map(compact)
        p["exact"] = p.pred_c == p.gold
        p["error_type"] = [classify(g, q) for g, q in zip(p.gold, p.pred_c)]
        p["digits_equal"] = p.error_type.isin(["correct", "extra_symbols"])
        p["cer"] = [levenshtein(g, q) / len(g) for g, q in zip(p.gold, p.pred_c)]
        frames.append(p)
    df = pd.concat(frames, ignore_index=True)
    df.to_csv(OUT / "results.csv", index=False, encoding="utf-8")

    # 1. konfigurácie
    rows = []
    for config, g in df.groupby("config"):
        k, n = int(g.exact.sum()), len(g)
        lo, hi = wilson(k, n)
        sec = g.drop_duplicates(["doc", "page"]).page_seconds.mean()
        rows.append({"config": config, "units": n, "exact": k / n, "ci_low": lo, "ci_high": hi,
                     "digits_equal": g.digits_equal.mean(), "cer": g.cer.mean(), "seconds_per_page": sec,
                     **{f"err_{t}": (g.error_type == t).mean() for t in
                        ["missing", "extra_symbols", "substitution", "extra_digits", "missing_digits"]}})
    by_config = pd.DataFrame(rows).sort_values("exact", ascending=False)
    by_config.to_csv(OUT / "summary_configs.csv", index=False, encoding="utf-8")
    print("\n=== Configurations (exact match, 95% Wilson CI) ===")
    print(by_config.round(3).to_string(index=False))

    base = df[df.config == "base"]
    if base.empty:
        return

    # 2. podľa vlastností čísla (base)
    base = base.assign(size_bucket=pd.cut(base.font_size, [0, 7, 8, 9, 10, 100],
                                          labels=["<=7", "7-8", "8-9", "9-10", ">10"]),
                       digits_bucket=pd.cut(base.n_digits, [2, 4, 6, 9, 20], labels=["3-4", "5-6", "7-9", "10+"]),
                       shaded_background=base.bg_gray < 240, gray_text=base.text_gray > 80,
                       line_gap=pd.cut(base.line_gap_pt.fillna(99), [-1, 0.5, 1, 2, 4, 100],
                                       labels=["<=0.5", "0.5-1", "1-2", "2-4", "none"]))
    parts = []
    for feature in ["bold", "italic", "negative", "gray_text", "shaded_background", "line_gap", "size_bucket",
                    "digits_bucket", "bank", "doc"]:
        g = base.groupby(feature, observed=True).agg(units=("exact", "size"), exact=("exact", "mean"),
                                                     cer=("cer", "mean")).reset_index()
        g.insert(0, "feature", feature)
        parts.append(g.rename(columns={feature: "value"}))
    by_feature = pd.concat(parts, ignore_index=True)
    by_feature.to_csv(OUT / "summary_features.csv", index=False, encoding="utf-8")
    print("\n=== base: by feature ===")
    print(by_feature.round(3).to_string(index=False))

    # 2b. výška čísla v pixeloch (veľkosť písma × rozlíšenie) pre konfigurácie, ktoré sa líšia len v DPI
    dpi_runs = df[df.config.isin(["base", "dpi150", "dpi200", "dpi400"])].copy()
    dpi_runs["dpi"] = dpi_runs.config.map({"base": 300, "dpi150": 150, "dpi200": 200, "dpi400": 400})
    dpi_runs["height_px"] = dpi_runs.height_pt * dpi_runs.dpi / 72
    dpi_runs["height_px_bucket"] = pd.cut(dpi_runs.height_px, [0, 15, 20, 25, 30, 35, 40, 50, 100])
    by_px = dpi_runs.groupby("height_px_bucket", observed=True).agg(
        units=("exact", "size"), exact=("exact", "mean"), missing=("error_type", lambda s: (s == "missing").mean()))
    by_px.to_csv(OUT / "summary_height_px.csv", encoding="utf-8")
    print("\n=== Tesseract (base + dpi runs): number height in pixels ===")
    print(by_px.round(3).to_string())

    # 3. segmentačné vs. rozpoznávacie chyby (base vs. crop na tých istých jednotkách)
    if "crop" in set(df.config):
        pair = base.set_index("unit_id")[["exact"]].join(
            df[df.config == "crop"].set_index("unit_id")[["exact"]], rsuffix="_crop")
        split = pd.Series({
            "both_correct": (pair.exact & pair.exact_crop).mean(),
            "segmentation_error (page wrong, crop right)": (~pair.exact & pair.exact_crop).mean(),
            "recognition_error (wrong in both)": (~pair.exact & ~pair.exact_crop).mean(),
            "crop_only_error (page right, crop wrong)": (pair.exact & ~pair.exact_crop).mean(),
        })
        split.to_csv(OUT / "summary_error_source.csv", header=["share"], encoding="utf-8")
        print("\n=== base vs crop: error source ===")
        print(split.round(3).to_string())

    # 4. zámeny číslic (rovnaký počet číslic)
    subs = base[base.error_type == "substitution"]
    conf_pairs = []
    for g, q in zip(subs.gold, subs.pred_c):
        gd, qd = re.sub(r"\D", "", g), re.sub(r"\D", "", q)
        conf_pairs += [f"{a}->{b}" for a, b in zip(gd, qd) if a != b]
    confusions = pd.Series(conf_pairs, dtype=str).value_counts().rename("count")
    confusions.to_csv(OUT / "summary_digit_confusions.csv", encoding="utf-8")
    print("\n=== base: digit confusions ===")
    print(confusions.head(15).to_string())

    # 5. istota Tesseractu vs. správnosť
    conf = base.dropna(subset=["conf"]).assign(
        conf_bucket=lambda d: pd.cut(d.conf, [-1, 50, 70, 80, 90, 95, 101]))
    by_conf = conf.groupby("conf_bucket", observed=True).agg(units=("exact", "size"), exact=("exact", "mean"))
    by_conf.to_csv(OUT / "summary_confidence.csv", encoding="utf-8")
    print("\n=== base: confidence vs exact ===")
    print(by_conf.round(3).to_string())

    # 5b. systematické vzory chýb podľa konfigurácie (bez 365.bank, kde dominuje vplyv pozadia)
    rows = []
    for config, g in df[df.bank != "365bank"].groupby("config"):
        err = g[~g.exact]
        pred = err.pred_c.fillna("").astype(str)
        has7 = g.gold.str.contains("7")
        rows.append({
            "config": config, "units": len(g), "errors": len(err),
            "errors_with_slash": int(pred.str.contains("/").sum()),
            "errors_merged_with_neighbour": int(sum(gg in pp and len(re.sub(r"\D", "", pp)) > len(re.sub(r"\D", "", gg))
                                                    for gg, pp in zip(err.gold, pred))),
            "exact_numbers_with_7": g[has7].exact.mean(), "exact_numbers_without_7": g[~has7].exact.mean(),
        })
    patterns = pd.DataFrame(rows).sort_values("errors")
    patterns.to_csv(OUT / "summary_patterns.csv", index=False, encoding="utf-8")
    print("\n=== Error patterns without 365.bank ===")
    print(patterns.round(3).to_string(index=False))

    # 6. príklady chýb
    examples = (base[~base.exact].groupby("error_type").head(15).sort_values("error_type")[["doc", "page", "error_type", "display_text", "pred", "conf",
                                              "bold", "font_size", "negative", "concept"]])
    examples.to_csv(OUT / "examples_errors.csv", index=False, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=["prepare", "features", "tesseract", "surya", "analyze"])
    ap.add_argument("--pages", type=int, default=6, help="pages per document (most tagged numbers)")
    ap.add_argument("--configs", nargs="*", default=list(CONFIGS), help="Tesseract configurations")
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args()
    if args.stage == "prepare":
        prepare(args.pages)
    elif args.stage == "features":
        visual_features()
    elif args.stage == "tesseract":
        run_tesseract(args.configs, args.workers)
    elif args.stage == "surya":
        run_surya()
    else:
        analyze()


if __name__ == "__main__":
    main()
