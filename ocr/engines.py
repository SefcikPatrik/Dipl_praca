"""OCR enginy so spoločným rozhraním: obrázok (numpy RGB) -> text.

Knižnice sa importujú až v konštruktore enginu, aby sa dal každý engine
spustiť aj v prostredí, kde ostatné knižnice nie sú (PaddleOCR má vlastné .venv-paddle).
"""
import math
import os
import re
import statistics
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def estimate_skew(polygons) -> float:
    """Odhadne natočenie strany (v radiánoch) ako medián sklonu horných hrán dlhších riadkov."""
    angles = []
    for poly in polygons:
        (x0, y0), (x1, y1) = poly[0], poly[1]          # ľavý horný a pravý horný roh
        if x1 - x0 > 100:                              # krátke úseky majú nespoľahlivý sklon
            angles.append(math.atan2(y1 - y0, x1 - x0))
    return statistics.median(angles) if angles else 0.0


def boxes_to_text(items, line_tolerance=0.5) -> str:
    """Zoradí rozpoznané úseky textu do riadkov podľa ich polohy na strane.

    items: zoznam (text, polygon), polygon = 4 rohy [ľavý horný, pravý horný,
    pravý dolný, ľavý dolný]. Detekčné modely (Paddle, Surya) vracajú úseky
    riadkov, nie súvislý text, preto ich treba poskladať v poradí čítania.

    1. Z polygónov odhadneme natočenie strany a súradnice "narovnáme".
       Bez toho sa pri natočenom skene susedné riadky pomiešajú.
    2. Úseky, ktorých zvislé stredy sú bližšie ako line_tolerance * výška
       úseku, patria do rovnakého riadku; v riadku ich zoradíme zľava doprava.
    """
    angle = estimate_skew([poly for _, poly in items])
    cos, sin = math.cos(angle), math.sin(angle)
    boxes = []
    for text, poly in items:
        # otočenie bodov o -angle okolo počiatku
        xs = [x * cos + y * sin for x, y in poly]
        ys = [-x * sin + y * cos for x, y in poly]
        boxes.append((text, (min(xs), min(ys), max(xs), max(ys))))

    boxes.sort(key=lambda it: (it[1][1] + it[1][3]) / 2)
    lines = []
    for text, box in boxes:
        center = (box[1] + box[3]) / 2
        height = box[3] - box[1]
        if lines and abs(center - lines[-1]["center"]) < line_tolerance * max(height, lines[-1]["height"]):
            lines[-1]["items"].append((box[0], text))
        else:
            lines.append({"center": center, "height": height, "items": [(box[0], text)]})
    return "\n".join(" ".join(t for _, t in sorted(line["items"])) for line in lines)


class TesseractOCR:
    def __init__(self, lang="slk", model="best"):
        import pytesseract
        pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
        self._tesseract = pytesseract
        # model: "best" (presnejší LSTM) alebo "standard" (rýchlejší)
        self.lang = lang
        self.tessdata = ROOT / "tessdata" / model
        self.name = f"tesseract_{lang}_{model}"

    def read(self, image: np.ndarray) -> str:
        # pytesseract delí config cez shlex, preto cesta bez úvodzoviek a s lomkami "/"
        config = f"--tessdata-dir {self.tessdata.as_posix()} --psm 3"
        return self._tesseract.image_to_string(image, lang=self.lang, config=config)


class EasyOCR:
    def __init__(self, lang="sk", gpu=True):
        import easyocr
        self.reader = easyocr.Reader([lang], gpu=gpu, verbose=False)
        self.name = f"easyocr_{lang}"

    def read(self, image: np.ndarray) -> str:
        # paragraph=True spojí slová do riadkov/odsekov v poradí čítania
        return "\n".join(self.reader.readtext(image, detail=0, paragraph=True))


class SuryaOCR:
    """Surya 0.17 (detekcia riadkov + transformer na rozpoznanie), beží na GPU."""

    def __init__(self):
        # 6 GB VRAM: predvolené dávky sú pre väčšie GPU, preto ich zmenšíme
        os.environ.setdefault("RECOGNITION_BATCH_SIZE", "32")
        os.environ.setdefault("DETECTOR_BATCH_SIZE", "4")
        os.environ.setdefault("DISABLE_TQDM", "true")   # bez progress barov pri každej strane
        from surya.detection import DetectionPredictor
        from surya.foundation import FoundationPredictor
        from surya.recognition import RecognitionPredictor
        self.detector = DetectionPredictor()
        self.recognizer = RecognitionPredictor(FoundationPredictor())
        self.name = "surya"

    def read(self, image: np.ndarray) -> str:
        from PIL import Image
        page = self.recognizer([Image.fromarray(image)], det_predictor=self.detector)[0]
        # Surya vkladá formátovacie HTML značky (<b>, <i>, <br>...), tie odstránime
        # a niekedy aj LaTeX medzery ("(328\ 349)" -> "(328 349)")
        items = [(re.sub(r"<[^>]+>", "", line.text).replace("\\ ", " "), line.polygon) for line in page.text_lines]
        return boxes_to_text([it for it in items if it[0].strip()])


class PaddleOCR:
    """PaddleOCR 3.x, model PP-OCRv6 pre latinku (lang="sk"); beží na GPU vo vlastnom .venv-paddle."""

    def __init__(self, lang="sk"):
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from paddleocr import PaddleOCR as _PaddleOCR
        self.ocr = _PaddleOCR(
            lang=lang,
            # natočenie a deformáciu strany v tomto experimente neriešime
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            # oneDNN akcelerácia v Paddle 3.3 na Windows padá (ConvertPirAttribute2RuntimeAttribute)
            enable_mkldnn=False,
        )
        self.name = f"paddleocr_{lang}"

    def read(self, image: np.ndarray) -> str:
        result = self.ocr.predict(image[:, :, ::-1].copy())[0]   # Paddle čaká BGR
        polygons = [p.tolist() if hasattr(p, "tolist") else p for p in result["rec_polys"]]
        items = list(zip(result["rec_texts"], polygons))
        return boxes_to_text([it for it in items if it[0].strip()])


ENGINES = {
    "tesseract_slk_best": lambda: TesseractOCR("slk", "best"),
    "tesseract_slk_standard": lambda: TesseractOCR("slk", "standard"),
    "tesseract_eng_best": lambda: TesseractOCR("eng", "best"),
    "easyocr_sk": lambda: EasyOCR("sk"),
    "surya": SuryaOCR,
    "paddleocr_sk": lambda: PaddleOCR("sk"),
}

# Enginy, ktoré bežia v hlavnom prostredí .venv (PaddleOCR má vlastné .venv-paddle)
MAIN_VENV_ENGINES = [n for n in ENGINES if not n.startswith("paddleocr")]


def create_engines(names):
    return [ENGINES[n]() for n in names]
