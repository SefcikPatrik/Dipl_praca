# Porovnanie OCR nástrojov na slovenských zmluvách

## 1. Dáta

**Kód:** [`ocr/data.py`](../ocr/data.py): `digital_pdf_pages` (vykreslenie digitálneho PDF), `scanned_pdf_pages`, `simulate_scan` (simulácia skenu)

Všetky dokumenty pochádzajú z **Centrálneho registra zmlúv** (crz.gov.sk). Sú to verejné slovenské zmluvy obcí a firiem, takže obsahujú presne to, čo chceme neskôr extrahovať: mená, adresy, IČO, DIČ, IBAN, sumy a dátumy.

| Dokument | Obsah | Typ |
|---|---|---|
| crz_4925094 | Zmluva o nájme bytu (obec Zbehy), strana 2 je dvojstĺpcová | sken 200 DPI, 4 strany |
| crz_4925113 | Kúpna zmluva (obec Žemberovce) | sken 200 DPI, 3 strany |
| crz_4925114 | Technická špecifikácia, tabuľka | sken 200 DPI, 8 strán |
| crz_4925115 | Zmluva o nájme garáže (Banská Bystrica) | sken, 8 strán, časť údajov začiernená |
| crz_4925105 | Zmluva o nájme bytu (Vysoké Tatry) | digitálne PDF |
| crz_4925107 | Dodatok k zmluve o IT službách (PSK) | digitálne PDF |
| crz_4925116 | Dodatok k zmluve o nájme (Michalovce) | digitálne PDF |
| crz_4925118 | Zmluva o poskytnutí dotácie (Bijacovce) | digitálne PDF |

- **Digitálne PDF:** správny text je v textovej vrstve. Strana sa vykreslí ako obrázok, prečíta OCR a porovná s textovou vrstvou.
- **Reálne skeny:** pečiatky, podpisy, začiernené údaje, tabuľky. Bez správneho textu; hodnotené kvalitatívne a kontrolnými súčtami IČO a IBAN.

## 2. Testované OCR enginy

**Kód:** [`ocr/engines.py`](../ocr/engines.py): `TesseractOCR`, `EasyOCR`, `SuryaOCR`, `PaddleOCR`, `create_engines`

| Názov | Popis | Hardvér |
|---|---|---|
| `surya` | Surya 0.17.1, detekcia riadkov + transformerový model (~1,3 GB), 90+ jazykov | GPU |
| `paddleocr_sk` | PaddleOCR 3.7, model **PP-OCRv6** pre latinku (`lang="sk"`) | GPU |
| `tesseract_slk_best` | Tesseract 5.4, slovenský model *tessdata_best* (LSTM) | CPU |
| `tesseract_slk_standard` | Tesseract 5.4, slovenský model *tessdata* (rýchlejší) | CPU |
| `easyocr_sk` | EasyOCR 1.7, slovenčina | GPU |
| `tesseract_eng_best` | Tesseract 5.4, **anglický** model, kontrola: čo spraví nesprávny jazykový model | CPU |

Hardvér: notebook s NVIDIA RTX 3060 Laptop (6 GB VRAM).

## 3. Metriky

**Kód:** [`ocr/metrics.py`](../ocr/metrics.py): `cer`, `wer`, `bag_of_words_f1`, `diacritics_recall`, `evaluate`

| Metrika | Význam | Lepšie |
|---|---|---|
| **CER** | chybovosť na znakoch (Levenshteinova vzdialenosť / počet znakov) | ↓ |
| **WER** | chybovosť na slovách | ↓ |
| **BoW F1** | F1 na slovách **bez ohľadu na poradie**, meria čisté rozpoznávanie | ↑ |
| **Diakritika** | podiel znakov s diakritikou (á, ä, č, ď, ľ, ô…) prečítaných presne | ↑ |

CER a WER penalizujú aj **iné poradie čítania** (napr. stĺpec s číslami odsekov vypísaný naraz). BoW F1 to ignoruje. Rozdiel medzi nimi ukazuje, či ide o chybu rozpoznávania, alebo rozloženia strany (layoutu).

## 4. Experiment 1: digitálne PDF s ground truth

**Kód:** [`ocr/experiment_digital.py`](../ocr/experiment_digital.py): `main`, `summarize`

10 strán, každá v troch kvalitách obrazu:
- `clean_300dpi`: dokonalý obraz,
- `scan_200dpi`: bežný sken (200 DPI, mierne natočenie, šum, JPEG),
- `bad_scan_150dpi`: zlý sken (150 DPI, natočenie až 2°, rozmazanie, silný šum, silná JPEG kompresia).

### Výsledky

| Podmienka | Engine | CER ↓ | WER ↓ | BoW F1 ↑ | Diakritika ↑ | Čas / strana |
|---|---|---:|---:|---:|---:|---:|
| **čistý 300 DPI** | **surya** | **0,9 %** | 6,0 % | 0,966 | **99,6 %** | 5,3 s |
| | paddleocr_sk | 2,6 % | 7,4 % | 0,932 | 90,4 % | **1,4 s** |
| | tesseract_slk_best | 3,2 % | **5,9 %** | **0,968** | 98,5 % | 3,4 s |
| | tesseract_slk_standard | 3,3 % | 6,8 % | 0,960 | 98,5 % | 2,5 s |
| | easyocr_sk | 3,4 % | 12,4 % | 0,895 | 98,7 % | 4,4 s |
| | tesseract_eng_best | 11,9 % | 46,5 % | 0,559 | 9,0 % | 1,6 s |
| **sken 200 DPI** | **surya** | **0,9 %** | **4,8 %** | **0,972** | **99,6 %** | 4,9 s |
| | paddleocr_sk | 2,7 % | 8,2 % | 0,925 | 89,8 % | **0,9 s** |
| | tesseract_slk_best | 2,8 % | 5,3 % | 0,968 | 99,5 % | 3,4 s |
| | tesseract_slk_standard | 2,8 % | 5,8 % | 0,962 | 99,6 % | 2,6 s |
| | easyocr_sk | 3,8 % | 14,1 % | 0,886 | 98,8 % | 3,5 s |
| | tesseract_eng_best | 12,1 % | 46,8 % | 0,551 | 9,0 % | 1,9 s |
| **zlý sken 150 DPI** | **surya** | **1,1 %** | **2,9 %** | **0,978** | **99,4 %** | 5,5 s |
| | paddleocr_sk | 2,7 % | 10,6 % | 0,900 | 85,6 % | **0,8 s** |
| | tesseract_slk_best | 4,2 % | 7,7 % | 0,950 | 98,0 % | 2,8 s |
| | tesseract_slk_standard | 4,3 % | 8,4 % | 0,943 | 98,0 % | 2,1 s |
| | tesseract_eng_best | 13,9 % | 49,5 % | 0,527 | 8,8 % | 1,4 s |
| | easyocr_sk | 16,3 % | 38,1 % | 0,690 | 72,3 % | 2,7 s |


### Čo z toho vyplýva

**1. Surya je jednoznačne najpresnejšia.** CER okolo 1 % vo všetkých kvalitách a 99,4–99,6 % správnej diakritiky, vrátane zriedkavých znakov (`spĺňať`, `akosť`, `ďalej`). Na zlom skene sa takmer nezhoršila (0,9 % → 1,1 %). Platí za to rýchlosťou (~5 s na stranu na GPU), potrebou GPU a licenciou modelu (zadarmo na výskum a pre malé firmy).

**2. PaddleOCR je najrýchlejší (~1 s na stranu), ale má systematickú chybu v mäkčeni.** Písmená `ľ`, `ť`, `ď` číta ako písmeno a apostrof: `prenajímatel'a`, `uhradit'`, `d'alej`. Tieto zámeny tvoria väčšinu jeho chýb (CER bez diakritiky je len 1,8 %). Model pre latinku je spoločný pre mnoho jazykov a mäkčeň nad `l`/`t`/`d` vyzerá ako apostrof. Pomôže to dobre opraviť jednoduchou **post-korekciou** (`l'` → `ľ`, `t'` → `ť`, `d'` → `ď`). Občas použije aj písmená z iných jazykov (`Ś`, `Ż`, `Ć` z poľštiny).

**3. Tesseract so slovenským modelom je stále veľmi dobrý a najpraktickejší.** Beží na CPU, je rýchly a stabilný. Na slovách (BoW F1 0,968) je na čistom obraze na úrovni Surye. Jeho vyšší CER spôsobuje hlavne **poradie čítania**: číslovanie odsekov (`2.1 2.2 …`) vypíše ako samostatný stĺpec.

**4. Jazykový model je kľúčový.** Anglický model Tesseractu prečíta správne len **9 % diakritiky** (`á→a`, `í→i`, `č→é`, `č→¢`).

**5. EasyOCR je najslabší zo slovenských modelov**, hlavne na zlých skenoch (CER 16 %, diakritika 72 %).

## 5. Experiment 2: reálne skeny

**Kód:** [`ocr/experiment_scans.py`](../ocr/experiment_scans.py): `main`, `summarize`

Prvé 2 strany každého skenu (spolu 7 strán).

### Hľadanie a validácia identifikátorov

**Kód:** [`ocr/validation.py`](../ocr/validation.py): `find_identifiers`, `is_valid_ico`, `is_valid_iban`

V textoch sme hľadali IČO a IBAN regulárnymi výrazmi a overili ich **kontrolným súčtom** (IČO: váhy mod 11, IBAN: mod 97). Referenciu tvorí **10 identifikátorov**, ktoré aspoň jeden engine našiel s platným kontrolným súčtom (5 × IČO, 5 × IBAN; číslo opakované na inej strane sa počíta znova).

| Engine | Nájdené | Čo chýba a prečo |
|---|---:|---|
| **tesseract_slk_best** | **9 / 10** | IČO na 094/s1: prečítané ako `1ČO`, regex nenašiel kľúčové slovo |
| surya | 8 / 10 | 2 × IBAN na 094/s2: **dvojstĺpcová strana**, riadky ľavého a pravého stĺpca sa spojili a IBAN sa roztrhol |
| paddleocr_sk | 8 / 10 | rovnako ako Surya: dvojstĺpcová strana 094/s2 |
| tesseract_slk_standard | 7 / 10 | `1ČO`, `SKI17` namiesto `SK17` |
| easyocr_sk | 6 / 10 | rozloženie formulára, `SKI7`, pokazený odsek pri pečiatke |
| tesseract_eng_best | 5 / 10 | `IČO` → `ICO` |

**Všetky nájdené čísla prešli kontrolným súčtom**, teda žiaden engine neprečítal IČO ani IBAN s chybnou číslicou. Problémy sú inde:
- **pokazené kľúčové slovo** (`1ČO`, `ICO`), ktoré regex nenájde,
- **poradie čítania:** Surya a PaddleOCR vracajú jednotlivé riadky so súradnicami; ich skladanie do textu predpokladá jeden stĺpec. Na dvojstĺpcovej strane spojí riadok zľava s riadkom sprava (`… 6677 prenajímateľa.` / `3001. 2. Nájomca …`). Tesseract má vlastnú analýzu rozloženia, ktorá stĺpce rozpozná.

### Kvalitatívne pozorovania

- **Bežné zmluvy** (094/s1, 113, 115) čítajú Surya, PaddleOCR aj Tesseract veľmi dobre, vrátane mien (`PhDr. Slavomír Bárczy`, `Ing. Miroslav Tóth`), adries a súm.
- **Tabuľka** (crz_4925114) bola pre Tesseract a EasyOCR nečitateľná. **Surya a PaddleOCR ju zvládli výrazne lepšie**, riadky tabuľky dávajú zmysel: `1 Hrniec 32/21 priemer: 32cm ks 1 106.75 106.75`.
- **Halucinácie Surye:** v okolí pečiatok a podpisov si Surya vymýšľa anglický text, ktorý v dokumente nie je: `AMERICAN STREET`, `NAME OF THE OWNER OF THE PERSONS` (tabuľka), `tradition to li` (kúpna zmluva, strana 2). Ide o typické správanie modelov s jazykovým dekodérom. Pri extrakcii by to mohlo vytvoriť **falošné entity**, preto je dôležitá validácia a filtrovanie podľa istoty (confidence).
- **Formulár „popis | hodnota":** EasyOCR spojí najprv celý ľavý stĺpec (`IČO: DIČ: IČ DPH: IBAN:`), takže sa stratí väzba kľúč → hodnota. Surya a PaddleOCR s naším skladaním riadkov väzbu zachovajú (`IČO: 36559504`).

### Poradie čítania pri natočenom skene

**Kód:** [`ocr/engines.py`](../ocr/engines.py): `estimate_skew` (odhad sklonu), `boxes_to_text` (zoradenie riadkov do textu)

Pri natočení strany o 2° sa susedné riadky pri zoraďovaní podľa osovo zarovnaných obdĺžnikov premiešajú. Surya mala vtedy na zlom skene CER 7,2 % pri BoW F1 0,978. Po narovnaní súradníc podľa odhadnutého sklonu riadkov (medián sklonu horných hrán) kleslo CER Surye na 1,1 % a PaddleOCR z 8,1 % na 2,7 %. Chyba poradia čítania sa v CER prejaví ako chyba rozpoznávania, preto sa sleduje aj metrika nezávislá od poradia (BoW F1).

## 6. Záver a odporúčania

| Kritérium | Víťaz |
|---|---|
| Presnosť (CER, diakritika) | **Surya** |
| Rýchlosť | **PaddleOCR** (~1 s/strana na GPU) |
| Odolnosť voči zlej kvalite | **Surya**, potom Tesseract |
| Tabuľky | **Surya / PaddleOCR** |
| Viacstĺpcový text, rozloženie | **Tesseract** (vlastná analýza layoutu) |
| Nenáročnosť (CPU, licencia, inštalácia) | **Tesseract** |
| Spoľahlivosť (bez halucinácií) | **Tesseract** |

Do ďalších meraní ostávajú Surya a Tesseract. EasyOCR a PaddleOCR sa ďalej nepoužívajú.
