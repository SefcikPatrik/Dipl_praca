"""Prečíta ľubovoľný PDF alebo obrázok vybraným OCR enginom a vypíše text + nájdené IČO/IBAN.

Spustenie:
    .venv\\Scripts\\python -m ocr.read_file data\\scans\\crz_4925113.pdf
    .venv\\Scripts\\python -m ocr.read_file moj_sken.jpg --engine surya
    .venv\\Scripts\\python -m ocr.read_file zmluva.pdf --pages 1 2 --output vystup.txt
"""
import argparse
import difflib
import time
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from ocr.data import scanned_pdf_pages
from ocr.engines import ENGINES, create_engines
from ocr.validation import find_identifiers

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}


def load_pages(path: Path, pages=None):
    """Vráti (číslo strany, obrázok RGB) pre PDF aj obrázok."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        # cv2.imread nevie cesty s diakritikou na Windows, preto cez imdecode
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
        yield 1, cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        return

    doc = pymupdf.open(path)
    for i, page in enumerate(doc):
        page_no = i + 1
        if pages and page_no not in pages:
            continue
        if page.get_images() and not page.get_text().strip():
            # sken: vezmeme pôvodný obrázok v natívnom rozlíšení
            yield next(p for p in scanned_pdf_pages(path) if p[0] == page_no)
        else:
            # digitálne PDF (alebo zmiešané): vyrenderujeme stranu na 300 DPI
            pix = page.get_pixmap(dpi=300)
            img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)
            yield page_no, img[:, :, :3].copy()


def main():
    ap = argparse.ArgumentParser(description="OCR jedného súboru (PDF alebo obrázok).")
    ap.add_argument("path", type=Path)
    ap.add_argument("--engine", default="tesseract_slk_best", choices=list(ENGINES))
    ap.add_argument("--pages", type=int, nargs="+", help="len vybrané strany (číslované od 1)")
    ap.add_argument("--output", type=Path, help="text uložiť aj do súboru")
    args = ap.parse_args()

    if not args.path.exists():
        # pri preklepe ponúkneme podobné súbory z rovnakého (alebo najbližšieho existujúceho) priečinka
        folder = args.path.parent
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        candidates = [p.name for p in folder.iterdir() if p.is_file()]
        similar = difflib.get_close_matches(args.path.name, candidates, n=3, cutoff=0.6)
        print(f"Súbor neexistuje: {args.path}")
        print(f"Najbližší existujúci priečinok: {folder.resolve()}")
        if similar:
            print("Nemysleli ste: " + ", ".join(similar) + "?")
        raise SystemExit(1)

    engine = create_engines([args.engine])[0]
    texts = []
    for page_no, img in load_pages(args.path, args.pages):
        start = time.perf_counter()
        text = engine.read(img)
        print(f"\n===== strana {page_no} ({engine.name}, {time.perf_counter() - start:.1f} s) =====\n")
        print(text)
        texts.append(text)

    found = [item for text in texts for item in find_identifiers(text)]
    print("\n===== nájdené identifikátory =====")
    for item in found:
        print(f"{item['type']:5s} {item['value']:26s} {'platný' if item['valid'] else 'NEPLATNÝ kontrolný súčet'}")
    if not found:
        print("(žiadne IČO ani IBAN)")

    if args.output:
        args.output.write_text("\n\n".join(texts), encoding="utf-8")
        print(f"\nText uložený do {args.output}")


if __name__ == "__main__":
    main()
