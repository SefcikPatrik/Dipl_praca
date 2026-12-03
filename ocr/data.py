"""Načítanie strán z PDF a simulácia skenovania."""
from pathlib import Path

import cv2
import numpy as np
import pymupdf


def digital_pdf_pages(path: Path, dpi=300, max_pages=None):
    """Vráti trojice (číslo strany, obrázok strany, text z textovej vrstvy = ground truth)."""
    doc = pymupdf.open(path)
    for i, page in enumerate(doc):
        if max_pages and i >= max_pages:
            break
        pix = page.get_pixmap(dpi=dpi)
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)
        yield i + 1, img[:, :, :3].copy(), page.get_text()


def scanned_pdf_pages(path: Path, max_pages=None):
    """Zo skenovaného PDF vytiahne pôvodné vložené obrázky (bez prepočítania DPI)."""
    doc = pymupdf.open(path)
    for i, page in enumerate(doc):
        if max_pages and i >= max_pages:
            break
        xref = max(page.get_images(), key=lambda im: im[2] * im[3])[0]  # najväčší obrázok na strane
        data = doc.extract_image(xref)["image"]
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        yield i + 1, cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


# Simulácia skenu: (cieľové DPI, max. natočenie °, rozmazanie, sigma šumu, kvalita JPEG)
CONDITIONS = {
    "clean_300dpi": None,
    "scan_200dpi": (200, 0.8, 0, 6, 60),
    "bad_scan_150dpi": (150, 2.0, 1, 14, 30),
}


def simulate_scan(img: np.ndarray, condition: str, seed=0, source_dpi=300) -> np.ndarray:
    params = CONDITIONS[condition]
    if params is None:
        return img
    dpi, max_angle, blur, noise_sigma, jpeg_quality = params
    rng = np.random.default_rng(seed)

    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    scale = dpi / source_dpi
    gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    # mierne natočenie papiera v skeneri
    h, w = gray.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), rng.uniform(-max_angle, max_angle), 1.0)
    gray = cv2.warpAffine(gray, m, (w, h), borderValue=255)

    if blur:
        gray = cv2.GaussianBlur(gray, (3, 3), blur)
    gray = np.clip(gray + rng.normal(0, noise_sigma, gray.shape), 0, 255).astype(np.uint8)

    # stratová JPEG kompresia, ako pri bežných skenoch
    _, buf = cv2.imencode(".jpg", gray, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
    gray = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
