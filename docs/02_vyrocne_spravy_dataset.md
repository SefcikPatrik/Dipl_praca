# Výročné správy bánk: dataset

## Zdroj

Výročné správy sú stiahnuté cez API Registra účtovných závierok (RÚZ). Register obsahuje tie isté súbory ako register CERI Národnej banky Slovenska.

Spolu je to **131 výročných správ 10 bánk za roky 2019–2025**:

| Typ dokumentu | Počet | Podiel |
|---|---:|---:|
| PDF s textovou vrstvou | 90 | 69 % |
| ESEF (XHTML s XBRL tagmi) | 21 | 16 % |
| PDF sken | 16 | 12 % |
| ZIP s PDF | 4 | 3 % |

ESEF podávajú od roku 2021 len banky s cennými papiermi na regulovanom trhu. Prevažujúcim typom dokumentu je PDF bez tagov.

## Pevný dataset na meranie

- **Správy:** 14 ESEF správ, posledné podanie za každú banku a rok.
  - 365.bank 2023–2025
  - ČSOB 2021
  - Tatra banka 2021–2025
  - VÚB 2021–2025
- **Výber podaní:** z 21 ESEF podaní má 5 rovnaké XHTML ako iné podanie, takže rôznych správ je 16. Opravené podania nahrádzajú pôvodné, čím zostáva 14.
- **Čísla:** z jednej ESEF správy sa načíta priemerne 540 údajov, z toho asi 420 čísel.

**Čo dávajú tagy a čo nie:**
- Tagy určujú **význam** čísla: pojem IFRS, obdobie a jednotku.
- Neurčujú jeho **polohu** v tabuľke.
- Väčšina ESEF správ vznikla prevodom z PDF a nemá skutočné HTML tabuľky. Čísla sú umiestnené na súradniciach.
- Polohu čísla na strane preto získavame z vytlačeného PDF (pozri [03_esef_ground_truth.md](03_esef_ground_truth.md)).

## Rozpoznanie tabuliek: predbežné porovnanie

Meria sa podiel čísel, ktoré metóda zaradila do správnej bunky so správnym textom. Hodnotených je 10 strán výkazov s 388 číslami.

| Metóda | Tatra banka 2024 | VÚB 2022 | Poznámka |
|---|---:|---:|---|
| Surya | 95,3 % | 98,2 % | riadky aj stĺpce takmer bezchybne |
| PaddleOCR | 69,8 % | 97,3 % | pri tabuľkách bez čiar zlučuje stĺpce |
| textová vrstva PDF, bez OCR | 30,2 % | 11,9 % | delí číslo podľa medzery: „166 967“ → „16“ a „6 967“ |

Podrobné meranie na celom datasete je v [05_meranie_ocr_4_urovne.md](05_meranie_ocr_4_urovne.md).
