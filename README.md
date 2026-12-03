# Extrakcia a overovanie údajov z výročných správ bánk

Diplomová práca, STU. Cieľom je zistiť, či sú čísla vo výročných správach slovenských bánk správne. Postup:

1. **Dáta:** výročné správy bánk z Registra účtovných závierok (RÚZ).
2. **Ground truth:** pri správach vo formáte ESEF poznáme správne čísla z XBRL tagov, po kontrole ich kvality.
3. **Čítanie:** OCR (Tesseract, Surya) prečíta čísla z PDF a porovná ich s ground truth na štyroch úrovniach: poloha, tabuľka, hodnota, riadok a stĺpec.
4. **Význam:** k prečítanému číslu priradiť pojem a obdobie (ďalší krok).
5. **Overenie:** porovnanie s registrami (RÚZ, RPO, GLEIF), so súčtami a s predchádzajúcim rokom.

## Dokumenty

1. [Porovnanie OCR nástrojov na slovenských zmluvách](docs/01_ocr_slovenske_zmluvy.md)
2. [Výročné správy bánk: dataset](docs/02_vyrocne_spravy_dataset.md)
3. [ESEF ako ground truth](docs/03_esef_ground_truth.md)
4. [Tesseract: príčiny chýb a pevná konfigurácia](docs/04_tesseract_konfiguracia.md)
5. [Meranie OCR na štyroch úrovniach](docs/05_meranie_ocr_4_urovne.md)
6. [Overenie údajov voči verejným registrom](docs/06_overenie_registre.md)

## Štruktúra

| Priečinok | Obsah |
|---|---|
| `reports/` | kód pre výročné správy: sťahovanie, ESEF a XBRL, kontrola ground truth, štúdia Tesseractu, meranie na 4 úrovniach, registre |
| `ocr/` | porovnanie OCR nástrojov na slovenských zmluvách (prvá časť práce) |
| `docs/` | odborné texty: metodika a výsledky |
| `results/` | súhrnné tabuľky výsledkov a overený ground truth (`results/reports/esef_quality/*/facts.csv`) |

Stiahnuté dokumenty (`data/`), modely Tesseractu (`tessdata/`) a veľké medzivýsledky v repozitári nie sú. Dajú sa stiahnuť alebo znova vygenerovať.

## Hlavné súbory

| Súbor | Čo robí |
|---|---|
| `reports/download.py` | stiahne výročné správy z RÚZ |
| `reports/xbrl_checks.py` | kontroly XBRL: súčty, znamienka voči nasledujúcemu roku, duplicity |
| `reports/esef_quality.py` | kontrola ESEF ako ground truth: poloha tagu na strane, text, obdobie, mierka |
| `reports/tesseract_study.py` | porovnanie 19 nastavení Tesseractu a Surya |
| `reports/ocr_levels.py` | meranie OCR na 4 úrovniach |
| `reports/entity_verify.py`, `reports/ruz_statements.py` | porovnanie s registrami |

## Spustenie

Windows, Python 3.12. Pre Tesseract treba nainštalovať [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) do `C:\Program Files\Tesseract-OCR\`. Modely `slk` a `eng` (`best` a `standard`) z [tessdata_best](https://github.com/tesseract-ocr/tessdata_best) a [tessdata](https://github.com/tesseract-ocr/tessdata) uložiť do `tessdata/best/` a `tessdata/standard/`.

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

.venv\Scripts\python -m reports.download
.venv\Scripts\python -m reports.esef_quality --stage render --workers 3
.venv\Scripts\python -m reports.esef_quality --stage analyze
.venv\Scripts\python -m reports.tesseract_study --stage prepare
.venv\Scripts\python -m reports.tesseract_study --stage tesseract --workers 10
.venv\Scripts\python -m reports.tesseract_study --stage surya
.venv\Scripts\python -m reports.tesseract_study --stage analyze
.venv\Scripts\python -m reports.ocr_levels --stage tesseract --workers 10
.venv\Scripts\python -m reports.ocr_levels --stage surya_ocr
.venv\Scripts\python -m reports.ocr_levels --stage surya_tables
.venv\Scripts\python -m reports.ocr_levels --stage analyze
```

PaddleOCR potrebuje samostatné prostredie (`requirements-paddle.txt`).
