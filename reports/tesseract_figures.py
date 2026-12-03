"""Obrázky do prezentácie k štúdii Tesseractu (reports/tesseract_study.py).

  obr1_porovnanie.png - tá istá strana 365.bank: Tesseract na pôvodnej strane vs. strana bez obrázkov v pozadí;
                        zelený rámček = číslo prečítané správne, červený = vynechané alebo zle prečítané
  obr2_detail.png     - výrez niekoľkých riadkov: pôvodná strana vs. bez pozadia
  obr3_banky.png      - úspešnosť po bankách: Tesseract, Tesseract bez pozadia, Surya

Výstup: vysvetlenia/obrazky/

Spustenie:  .venv\\Scripts\\python -m reports.tesseract_figures
"""
import re

import matplotlib
import numpy as np
import pandas as pd
import pymupdf
from PIL import Image, ImageDraw, ImageFont

from ocr.engines import ROOT
from reports.tesseract_study import OUT, render

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

FIG_DIR = ROOT / "vysvetlenia" / "obrazky"
DOC, PAGE = "365bank_2024_rocna_financna_sprava_11670953", 92
DPI = 150                       # na zobrazenie stačí menšie rozlíšenie než pri OCR (300)
GREEN, RED = (0, 150, 60), (220, 30, 30)
BANKS = {"365bank": "365.bank", "csob": "ČSOB", "tatra": "Tatra banka", "vub": "VÚB"}


def compact(text) -> str:
    return re.sub(r"[\s()\-–−]", "", str(text)) if pd.notna(text) else ""


def predictions(config: str) -> pd.DataFrame:
    units = pd.read_csv(OUT / "units.csv")
    p = pd.read_csv(OUT / f"predictions_{config}.csv").merge(units, on="unit_id")
    p["ok"] = [compact(a) == compact(b) for a, b in zip(p["pred"], p["display_text"])]
    return p


def page_image(pdf_path: str, page_no: int, no_background: bool) -> Image.Image:
    page = pymupdf.open(ROOT / pdf_path)[page_no - 1]
    if no_background:
        # rovnaký zásah ako konfigurácia no_background v tesseract_study.run_page
        for info in page.get_image_info():
            page.add_redact_annot(info["bbox"])
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_NONE)
    return Image.fromarray(render(page, DPI))


def draw_units(img: Image.Image, units: pd.DataFrame) -> Image.Image:
    scale = DPI / 72
    img = img.copy()
    d = ImageDraw.Draw(img)
    for r in units.itertuples():
        box = [r.x0 * scale - 3, r.y0 * scale - 3, r.x1 * scale + 3, r.y1 * scale + 3]
        d.rectangle(box, outline=GREEN if r.ok else RED, width=3)
    return img


def crop_to_units(img: Image.Image, units: pd.DataFrame, margin: int = 40) -> tuple:
    scale = DPI / 72
    return (max(int(units.x0.min() * scale) - margin - 300, 0), max(int(units.y0.min() * scale) - margin - 60, 0),
            min(int(units.x1.max() * scale) + margin, img.width), min(int(units.y1.max() * scale) + margin, img.height))


def figure_comparison():
    base, nb = predictions("base"), predictions("no_background")
    sel = lambda p: p[(p["doc"] == DOC) & (p["page"] == PAGE)]
    b, n = sel(base), sel(nb)
    pdf_path = b["pdf_path"].iloc[0]
    left = draw_units(page_image(pdf_path, PAGE, False), b)
    right = draw_units(page_image(pdf_path, PAGE, True), n)
    box = crop_to_units(left, b)
    left, right = left.crop(box), right.crop(box)
    out = Image.new("RGB", (left.width * 2 + 30, left.height), "white")
    out.paste(left, (0, 0))
    out.paste(right, (left.width + 30, 0))
    title_font = ImageFont.truetype("arial.ttf", 26)
    for x, img_units, title in ((0, b, "Tesseract"), (left.width + 30, n, "Bez obrázkov v pozadí")):
        d = ImageDraw.Draw(out)
        d.rectangle([x, 0, x + left.width, 46], fill="white")
        d.text((x + 12, 8), f"{title}: správne {int(img_units.ok.sum())} z {len(img_units)}",
               fill="black", font=title_font)
    out.save(FIG_DIR / "obr1_porovnanie.png")

    # detail: niekoľko riadkov pri väčšom zväčšení
    rows = b.sort_values("y0").iloc[:12]
    scale = DPI / 72
    box = (int(rows.x0.min() * scale) - 350, int(rows.y0.min() * scale) - 15,
           int(rows.x1.max() * scale) + 20, int(rows.y1.max() * scale) + 15)
    a = page_image(pdf_path, PAGE, False).crop(box)
    c = page_image(pdf_path, PAGE, True).crop(box)
    out = Image.new("RGB", (a.width, a.height * 2 + 20), "white")
    out.paste(a, (0, 0))
    out.paste(c, (0, a.height + 20))
    out = out.resize((out.width * 2, out.height * 2), Image.LANCZOS)
    out.save(FIG_DIR / "obr2_detail.png")
    print("strana", DOC, PAGE, "base", int(b.ok.sum()), "/", len(b), "no_background", int(n.ok.sum()), "/", len(n))


def figure_banks():
    rows = []
    for config, label in (("base", "Tesseract"), ("no_background", "Tesseract bez pozadia"), ("surya", "Surya")):
        p = predictions(config)
        for bank, g in p.groupby("bank"):
            rows.append({"bank": BANKS[bank], "config": label, "ok": 100 * g["ok"].mean()})
    t = pd.DataFrame(rows).pivot(index="bank", columns="config", values="ok")
    t = t[["Tesseract", "Tesseract bez pozadia", "Surya"]].loc[list(BANKS.values())]
    ax = t.plot.bar(figsize=(9, 4.8), color=["#d9534f", "#f0ad4e", "#5cb85c"], width=0.8, rot=0)
    for cont in ax.containers:
        ax.bar_label(cont, fmt="%.0f", fontsize=9)
    ax.set_ylabel("správne prečítané čísla (%)")
    ax.set_xlabel("")
    ax.set_ylim(0, 110)
    ax.legend(loc="lower right")
    ax.set_title("Čísla v tabuľkách výročných správ: 3115 čísel zo 14 správ")
    plt.tight_layout()
    plt.savefig(FIG_DIR / "obr3_banky.png", dpi=150)
    print(t.round(1).to_string())


def main():
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    figure_comparison()
    figure_banks()


if __name__ == "__main__":
    main()
