# Tesseract na číslach vo výročných správach: príčiny chýb a pevná konfigurácia

## 1. Dáta

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `select_documents`, `prepare` (výber strán a čísel); tlač XHTML cez `esef_quality.render_located`

| | |
|---|---|
| Dokumenty | 14 ESEF správ: 365.bank 2023–2025, ČSOB 2021, Tatra banka 2021–2025, VÚB 2021–2025. Pri opakovaných podaniach sa berie posledné, duplicitné XHTML sú vynechané. |
| Strany | 6 strán na dokument s najväčším počtom tagovaných čísel, spolu **84 strán** (finančné výkazy a poznámky) |
| Hodnotené čísla | **3115** (365.bank 589, ČSOB 163, Tatra 1111, VÚB 1252) |

Postup prípravy:
1. XHTML z ESEF balíka sa vytlačí cez Chrome (headless) do PDF.
2. Strany PDF sa vykreslia ako obrázok.
3. OCR číta len obrázok.

## 2. Metodika

### 2.1 Správna odpoveď (ground truth)

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `prepare` (text a poloha čísla), `typography` (písmo, veľkosť, tučnosť), `visual_features` a `line_gap` (jas, vzdialenosť k čiare)

Ručná anotácia nie je potrebná. Pri každom hodnotenom čísle poznáme:
- **správny text:** zobrazená hodnota z XBRL tagu `ix:nonFraction` (napr. `187 166`),
- **polohu na strane:** obdĺžnik čísla v textovej vrstve vytlačeného PDF (súradnice v bodoch PDF),
- **vlastnosti:**

| Vlastnosť | Zdroj | Ako sa určí |
|---|---|---|
| písmo, veľkosť, tučné, kurzíva | textová vrstva PDF | priamo z PDF |
| záporné číslo | tag | atribút `sign="-"` |
| jas pozadia a písma | vykreslený obrázok | medián a 5. percentil pixelov v oblasti čísla |
| vzdialenosť k najbližšej vodorovnej čiare | vykreslený obrázok | riadok pixelov, kde je aspoň 30 % bodov výrazne tmavších ako pozadie |

**Ktoré čísla sa hodnotia:** tagované čísla s aspoň 3 číslicami, ktoré sú na strane práve raz. Číslo nesmie byť časťou väčšieho čísla, napríklad `143` v `757 143`.

### 2.2 Priradenie výstupu OCR k číslu

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `match_words`

Výstup OCR sa porovnáva **na mieste čísla**, nie v celom texte strany:
- vezmú sa slová OCR, ktoré sa prekrývajú s polohou čísla (aspoň 30 % plochy slova alebo 50 % plochy čísla),
- zoradia sa zľava doprava a spoja.

Pri Surya sú presné len súradnice celých riadkov (súradnice slov a znakov vracia verzia 0.17 zdegenerované). Poloha slova v riadku sa preto odhaduje pomerne podľa poradia znakov v texte riadku.

### 2.3 Metriky

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `compact` (normalizácia), `levenshtein`, `classify` (typ chyby), `wilson` (interval spoľahlivosti), `analyze`

Pred porovnaním sa z oboch textov odstránia medzery a znamienka na okrajoch (`( ) -`), lebo znamienko nie je súčasťou zobrazenej hodnoty tagu.

| Metrika | Definícia |
|---|---|
| **exact** (presná zhoda) | podiel čísel, ktorých text z OCR = správny text |
| 95 % interval spoľahlivosti | Wilsonov interval pre podiel |
| **digits_equal** | podiel čísel so zhodnými číslicami (povolený navyše iný znak, napr. `241 7/63`) |
| **CER** (znaková chybovosť) | Levenshteinova vzdialenosť(správny, OCR) / dĺžka správneho textu, priemer cez čísla |
| **typ chyby** | `missing` (OCR na mieste nič nevrátilo), `extra_symbols` (číslice sedia, je tam iný znak navyše), `substitution` (rovnaký počet číslic, niektoré iné), `extra_digits` (číslic je viac), `missing_digits` (číslic je menej) |

### 2.4 Konfigurácie (každá na tých istých 3115 číslach)

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `CONFIGS` (zoznam konfigurácií), `render` (vykreslenie strany), `remove_lines`, `tesseract_data` (volanie Tesseractu), `run_page`, `run_tesseract`, `run_surya`

| Konfigurácia | Čo sa mení oproti `base` |
|---|---|
| `base` | Tesseract 5.4, model `slk` best, `--psm 3` (automatická segmentácia), 300 DPI |
| `psm4`, `psm6`, `psm11` | segmentácia strany: stĺpce / jeden blok textu / riedky text |
| `dpi150`, `dpi200`, `dpi400` | rozlíšenie obrázka |
| `otsu` | binarizácia obrázka (Otsu) |
| `standard`, `eng` | rýchlejší slovenský model / anglický model |
| `remove_lines` | z obrázka sa odstránia vodorovné čiary a svetlé podfarbenie |
| `no_background` | **kontrolný pokus:** strana sa vykreslí bez rastrových obrázkov (text a vektorová grafika ostanú) |
| `eng_remove_lines`, `eng_dpi200`, `dpi200_remove_lines`, `eng_dpi200_remove_lines` | kombinácie najlepších samostatných zmien |
| `crop`, `crop_digits` | každé číslo samostatne vystrihnuté (výška 40 px, `--psm 7`), `crop_digits` povoľuje len číslice a znamienka |
| `surya` | Surya 0.17 (GPU) na porovnanie |

## 3. Výsledky

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `analyze`

| Konfigurácia | exact (95 % CI) | CER | missing | exact bez 365.bank | exact 365.bank | s / strana |
|---|---|---:|---:|---:|---:|---:|
| `base` | 85,4 % (84,1 %–86,6 %) | 11,6 % | 9,5 % | 95,2 % | 43,3 % | 5,6 |
| `psm4` | 85,6 % (84,3 %–86,8 %) | 11,5 % | 9,4 % | 95,5 % | 43,1 % | 5,6 |
| `psm6` | 86,3 % (85,0 %–87,5 %) | 14,8 % | 2,4 % | 95,2 % | 47,9 % | 6,1 |
| `psm11` | 86,1 % (84,8 %–87,2 %) | 9,2 % | 5,7 % | 94,3 % | 50,6 % | 5,9 |
| `dpi150` | 80,7 % (79,3 %–82,1 %) | 15,0 % | 3,9 % | 94,9 % | 19,9 % | 3,9 |
| `dpi200` | 88,4 % (87,2 %–89,5 %) | 9,2 % | 3,9 % | 97,5 % | 49,4 % | 5,3 |
| `dpi400` | 74,5 % (73,0 %–76,0 %) | 17,7 % | 12,9 % | 85,2 % | 28,9 % | 6,9 |
| `otsu` | 83,9 % (82,6 %–85,2 %) | 11,9 % | 9,4 % | 93,9 % | 40,9 % | 5,2 |
| `standard` | 86,1 % (84,8 %–87,3 %) | 11,6 % | 9,5 % | 96,1 % | 43,1 % | 4,1 |
| `eng` | 87,0 % (85,8 %–88,1 %) | 11,4 % | 9,5 % | **98,0 %** | 39,7 % | 2,8 |
| `remove_lines` | 89,8 % (88,7 %–90,8 %) | 5,9 % | 3,7 % | 92,4 % | 78,8 % | 4,7 |
| `eng_remove_lines` | 92,8 % (91,8 %–93,6 %) | 5,2 % | 3,7 % | 96,3 % | 77,8 % | 4,7 |
| `dpi200_remove_lines` | 90,3 % (89,2 %–91,3 %) | 7,2 % | 3,5 % | 95,4 % | 68,4 % | 8,0 |
| `eng_dpi200_remove_lines` | 88,0 % (86,8 %–89,1 %) | 7,8 % | 3,5 % | 93,4 % | 64,5 % | 3,9 |
| `eng_dpi200` | 84,4 % (83,1 %–85,7 %) | 10,4 % | 3,7 % | 94,4 % | 41,8 % | 4,5 |
| `no_background` | 94,8 % (93,9 %–95,5 %) | 2,1 % | 0,4 % | 95,4 % | **92,2 %** | 6,1 |
| `crop` | 76,8 % (75,3 %–78,2 %) | 16,2 % | 12,2 % | 89,8 % | 21,1 % | – |
| `crop_digits` | 82,5 % (81,1 %–83,8 %) | 14,7 % | 13,1 % | 95,4 % | 27,0 % | – |
| **`surya`** | **98,5 % (98,0 %–98,9 %)** | **1,0 %** | 0,1 % | **99,6 %** | **93,9 %** | 7,3 |

Čas na stranu: Tesseract bežal v 10 paralelných procesoch na CPU, Surya na GPU (RTX 3060 Laptop). Časy sú preto len orientačné.

## 4. Príčiny chýb

### 4.1 Rastrové pozadie tabuľky (365.bank): hlavná príčina

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `run_page` (konfigurácia `no_background`: odstránenie obrázkov zo strany), `remove_lines`

Pri 365.bank sú **bodkované oddeľovače riadkov vložené ako rastrové obrázky** (cez celú šírku tabuľky). Sivé podfarbenie stĺpca je vektorová grafika a po odstránení obrázkov ostáva. Tesseract pri automatickej segmentácii strany vynechá celé riadky tabuľky: **85 % chýb pri 365.bank je typ `missing`**.

**Dôkaz kontrolným pokusom.** Tá istá strana, tie isté čísla, len bez obrázka v pozadí:

| | `base` | `no_background` |
|---|---:|---:|
| 365.bank | 43,3 % | **92,2 %** |
| ostatné banky | 95,2 % | 95,4 % |

Odstránenie pozadia ostatné banky neovplyvní, 365.bank zlepší o 49 percentuálnych bodov.

**Praktická oprava** `remove_lines` (odstránenie čiar a podfarbenia z obrázka) zlepší 365.bank na 78,8 %. Pri ostatných bankách však zhorší výsledok z 95,2 % na 92,4 %, lebo maže aj podčiarknutie pri súčtoch. Treba ju zlepšiť alebo použiť len tam, kde sa pozadie zistí.

Samotné podfarbenie, drobné písmo ani blízkosť čiary príčinou nie sú. Mimo 365.bank:
- čísla na sivom pozadí majú úspešnosť 98,0 %,
- písmo do 7 bodov 97,4 %.

### 4.2 Slovenský model číta číslicu 7 ako lomku „/“

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `analyze` (tabuľka zámen číslic a chýb so znakom „/“)

Mimo 365.bank obsahuje **54 zo 120 chýb** konfigurácie `base` znak `/`. Príklady: `53 705` → `53 7/05`, `87 420` → `8/ 420`, `22 873 363` → `228/3363`.

| Konfigurácia | chyby | z toho s „/“ | exact čísla so 7 | exact čísla bez 7 |
|---|---:|---:|---:|---:|
| `dpi150` (slk) | 129 | 0 | 94,1 % | 95,4 % |
| `dpi200` (slk) | 63 | 0 | 97,4 % | 97,6 % |
| `base` = 300 DPI (slk) | 120 | 54 | 90,8 % | 98,0 % |
| `dpi400` (slk) | 374 | 209 | 72,0 % | 93,2 % |
| `crop`, 40 px (slk) | 258 | 129 | 81,4 % | 94,9 % |
| `eng`, 300 DPI | 50 | **0** | 97,5 % | 98,3 % |
| `surya` | 10 | 0 | 99,7 % | 99,6 % |

Chyba sa objavuje **len pri slovenskom modeli** a **rastie s veľkosťou písma v pixeloch**. Pri 200 DPI nevzniká, pri 400 DPI je najčastejšia. Anglický model ju nerobí. Pravdepodobne ide o vlastnosť trénovacích dát slovenského modelu, ktoré obsahujú málo číslic v tejto veľkosti.

Tým sa vysvetľuje aj to, že **vystrihnuté čísla (`crop`) sú horšie ako celá strana**: výrez sa zväčší na 40 px, čo je presne oblasť, kde chyba „7 → /“ prevažuje. Kontrolný výrez preto nie je vhodný na oddelenie chýb segmentácie od chýb rozpoznania.

### 4.3 Veľkosť textu v pixeloch

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `analyze` (úspešnosť podľa výšky čísla v pixeloch)

Výška čísla v pixeloch = výška v bodoch × DPI / 72. Spájajú sa konfigurácie `base`, `dpi150`, `dpi200`, `dpi400`, mimo 365.bank:

| výška čísla | čísla | exact |
|---|---:|---:|
| 10–15 px | 653 | 86,2 % |
| 15–20 px | 2002 | **98,0 %** |
| 20–25 px | 1492 | 96,9 % |
| 25–30 px | 1558 | **97,9 %** |
| 30–35 px | 418 | 91,4 % |
| 35–40 px | 1584 | 94,8 % |
| 40–50 px | 1311 | 91,1 % |
| 50–80 px | 1086 | 77,7 % |

Tesseract je najlepší pri výške čísla **15–30 px**. Pevné rozlíšenie 300 DPI to nezaručí, lebo veľkosť písma sa medzi dokumentmi líši (5–9 bodov). Lepšie je zvoliť DPI podľa veľkosti písma.

### 4.4 Ďalšie vzory

- **Zlúčenie so susedným číslom:** pri úzkych stĺpcoch Tesseract spojí dve čísla do jedného slova (`1 427` → `1427578`). Pri `dpi200` je to 21 zo 63 chýb.
- **Tučné písmo** (súčtové riadky): 91,0 % oproti 95,4 % pri bežnom písme (mimo 365.bank).
- **Zámena číslic** (`substitution`) je zriedkavá, týka sa 0,8 % čísel.
- **Segmentácia strany** (`psm`) má malý vplyv (±1 p. b. mimo 365.bank).

### 4.5 Istota Tesseractu ako signál chyby (`base`, všetky banky)

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `analyze` (úspešnosť podľa istoty)

| istota | čísla | exact |
|---|---:|---:|
| ≤ 50 | 41 | 22,0 % |
| 50–70 | 108 | 70,4 % |
| 70–80 | 289 | 88,9 % |
| 80–90 | 640 | 93,4 % |
| 90–95 | 1174 | 98,8 % |
| > 95 | 566 | 99,1 % |

Čísla s istotou pod 80 je vhodné označiť na kontrolu, napríklad kontrolou súčtov z taxonómie banky. Pozor: chýbajúce čísla (`missing`) istotu nemajú, takže tento signál ich nezachytí.

## 5. Závery

1. **Tesseract v základnom nastavení** prečíta presne 85,4 % čísel (95 % CI 84,1–86,6 %). Bez 365.bank je to 95,2 %.
2. **Hlavná príčina chýb je rastrové pozadie tabuľky** (bodkované oddeľovače riadkov ako rastrové obrázky). Tesseract vtedy vynechá celé riadky. Potvrdil to kontrolný pokus: bez pozadia stúpne 365.bank zo 43 % na 92 %.
3. **Druhá príčina je zámena 7 → „/“ v slovenskom modeli** pri väčšom písme. Pri číselných údajoch je lepší anglický model (98,0 % mimo 365.bank) alebo nižšie rozlíšenie (200 DPI: 97,5 %).
4. **Optimálna výška čísla pre Tesseract je 15–30 px.** Viac pixelov nepomáha: pri 400 DPI je úspešnosť 74,5 %.
5. **Surya** dosahuje 98,5 % na všetkých dokumentoch a 93,9 % aj pri 365.bank. Rastrové pozadie ju takmer neovplyvňuje.

## 6. Pevná konfigurácia pre ďalšie merania

**Kód:** [`reports/tesseract_study.py`](../reports/tesseract_study.py): `CONFIGS` (`base`, `eng_remove_lines`); [`reports/ocr_levels.py`](../reports/ocr_levels.py): `ENGINES`

| Označenie | Nastavenie | Úloha |
|---|---|---|
| **Tesseract A** (`base`) | Tesseract 5.4, model `slk` best, `--psm 3`, 300 DPI, bez úpravy obrázka | baseline |
| **Tesseract B** (`eng_remove_lines`) | Tesseract 5.4, model `eng` best, `--psm 3`, 300 DPI, odstránenie vodorovných čiar a svetlého podfarbenia | najlepšia konfigurácia použiteľná na ľubovoľný dokument |
| **Surya** | Surya 0.17, 300 DPI, GPU | porovnanie |

**Tesseract B:**
- rieši obe hlavné príčiny chýb (kap. 4.1 a 4.2);
- oproti A má o 7,4 p. b. viac presne prečítaných čísel, intervaly spoľahlivosti sa neprekrývajú;
- na nezávislých dátach (4 307 čísel na 92 stranách, [05_meranie_ocr_4_urovne.md](05_meranie_ocr_4_urovne.md)) sa poradie potvrdilo: B 90,5 %, A 85,3 %.

**Prečo nie `no_background` (94,8 %):** odstraňuje rastrové obrázky zo súboru PDF. Pri skene alebo PDF bez vektorového textu to nie je možné. Ide o kontrolný pokus.

**Výhrady:**
- `remove_lines` zhoršuje výsledok pri Tatra banke: samotný model `eng` má 97,7 %, s `remove_lines` 94,0 %.
- Konfiguráciu B sme vyberali na tých istých číslach, na ktorých ju hodnotíme.

## 7. Obmedzenia

- Dokumenty sú XHTML vytlačené cez Chrome, nie skeny. Šum skenovania (natočenie, rozmazanie) tu nie je.
- 4 banky, z toho 365.bank ako jediná s rastrovým pozadím. Vplyv pozadia treba overiť na ďalších dokumentoch.
- Pri Surya sa poloha slov odhaduje z riadku. Časť jej zostávajúcich chýb pri 365.bank vzniká týmto odhadom, nie samotným OCR (napr. riadok `2 848 31 012 676` spája dva riadky tabuľky).
- Hodnotia sa len tagované čísla, ktoré sú na strane práve raz.
