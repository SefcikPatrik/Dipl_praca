# Dajú sa ESEF správy použiť ako ground truth?

## Zhrnutie

- **Áno, s vyradením malej časti čísel.** Zo 14 posledných podaní (bez duplicitných súborov) je **6 058 číselných tagov**, z toho **5 978 (98,7 %)** prešlo všetkými kontrolami a dá sa použiť ako ground truth.
- **Poloha:** každý číselný tag (100 % v 16 rôznych správach) je vo vytlačenej správe viditeľný a na jeho mieste je vytlačené presne to isté číslo. Polohu sme nehľadali podľa textu, ale získali presne z tagu.
- **Obdobie:** pri 92 % čísel sme rok obdobia z tagu overili proti roku vytlačenému v hlavičke stĺpca alebo v názve riadku. Pri ostatných sa rok zo strany nedá určiť.
- **Jednotky:** všetky peňažné tagy majú menu EUR. Mierka tagu (tisíce) sedí s jednotkou uvedenou na strane pri všetkých číslach, kde je jednotka uvedená.
- **Chyby v tagoch:** opačné znamienko (46 tagov), chybná presnosť `decimals` (298 tagov v jednej správe), počiatočný stav s dátumom 1. 1. namiesto 31. 12. (42 tagov), jeden nesedliaci súčet.
- **Chyby vo vytlačenej správe, nie v tagoch:** dve správy majú zlý rok v hlavičke tabuľky. Tag je správny, vytlačený rok nie.
- **Formálna stránka:** ESEF správy prejdú validátorom, ale len VÚB 2021–2022 má čísla v skutočných HTML tabuľkách. Ostatné banky čísla len umiestňujú na súradnice, takže štruktúru tabuľky (riadok, stĺpec) zo samotného ESEF získať nemožno.

---

## 1. Postup

**Kód:**
- [`reports/esef_quality.py`](../reports/esef_quality.py) (kontrola ground truth)
- [`reports/xbrl_checks.py`](../reports/xbrl_checks.py) (znamienká, súčty, duplicity, formálne kontroly)
- [`reports/entity_verify.py`](../reports/entity_verify.py) (údaje o firme)

Kontrolovali sme všetkých 21 ESEF podaní (4 banky, 2021–2025). Pri 5 z nich je XHTML totožné s iným podaním, takže rôznych správ je 16.

**Poloha čísla.** ESEF neobsahuje súradnice. Správu preto vytlačíme do PDF tak, že každý číselný tag je v nej neviditeľný odkaz s poradovým číslom tagu. Z PDF potom pre každý tag vieme presnú stranu a obdĺžnik. Neviditeľný tag by odkaz v PDF nemal. Funkcie `render_located` (zabalenie tagov do odkazov a tlač cez Chrome) a `fact_rects` (načítanie obdĺžnikov z PDF).

**Kontroly pre každý číselný tag:**

| Kontrola | Čo porovnávame | Funkcia |
|---|---|---|
| poloha | tag je vo vytlačenej správe viditeľný | `fact_rects` |
| text | číslice vytlačené na mieste tagu = číslice zobrazenej hodnoty tagu | `text_at` |
| obdobie | rok konca obdobia v tagu = rok vytlačený pri čísle (hlavička stĺpca, názov riadku „Stav k 31. decembru 2024“, pri výkaze zmien vo vlastnom imaní riadok so stavom nad pohybmi) | `header_year`, `balance_year` |
| mierka | `scale` tagu = jednotka uvedená na strane („tis. EUR“, „€ ‘000“) | `page_scale` |
| mena | peňažný tag je v EUR | `parse_units` |
| presnosť | `decimals` zodpovedá zobrazenému číslu (tisíce → `decimals = -3`) | `analyze_document`; `xbrl_checks.check_decimals` |
| znamienko | rovnaký fakt má v správe za nasledujúci rok opačné znamienko (kontrola s overenou presnosťou 100 % z predchádzajúcej práce) | `xbrl_checks.check_other_report` (nasledujúci rok), načítané cez `known_errors` |
| súčty | súčtové vzťahy z taxonómie banky sedia | `xbrl_checks.check_calculations`, `calculation_suspects` |
| údaje o firme | názov, adresa, LEI, základné imanie a ďalšie údaje sedia s registrami (GLEIF, RPO, RÚZ) | `entity_verify.verify` |

Číslo je **použiteľné ako ground truth**, ak je viditeľné, text sedí, obdobie a mierka nie sú v rozpore so stranou, mena je EUR a nemá chybné znamienko ani súčet. Chybné `decimals` a údaje o firme číslo nevyraďujú: nemenia jeho hodnotu ani význam, uvádzame ich ako výhradu. Rozhodnutie robí `analyze_document`, hodnotenie celej správy `verdict`.

**Overenie samotnej kontroly.** Každú nezhodu sme prezreli na strane. Prvé verzie kontroly hlásili aj nezhody, ktoré neboli chybou správy, napríklad keď zobrali rok zo záhlavia strany „Výročná správa 2024“, alebo pri bodkovaných číslach, ktoré správa kreslí viackrát cez seba. Tie sme opravili. Po oprave ostala jedna známa falošná nezhoda (VÚB 2024, popis riadku „31. december / 2023“ je rozdelený do dvoch riadkov).

---

## 2. Výsledky po správach

Bez duplicitných súborov. „v1“ je pôvodné podanie, ktoré banka neskôr opravila.

| Správa | Číselné tagy | Poloha a text | Obdobie overené / nedá sa určiť / nesedí | Chyby v tagoch | Použiteľné čísla |
|---|---:|---:|---|---|---:|
| 365.bank 2023 | 369 | 100 % | 369 / 0 / 0 | 18 znamienok, 298 × `decimals`, údaje o firme* | 350 (94,9 %) |
| 365.bank 2024 v1 | 289 | 100 % | 261 / 0 / **28** | 7 znamienok, údaje o firme | 255 (88,2 %) |
| 365.bank 2024 | 336 | 100 % | 308 / 0 / **28** | – | 308 (91,7 %) |
| 365.bank 2025 | 322 | 100 % | 308 / 14 / 0 | 1 súčet | 321 (99,7 %) |
| ČSOB 2021 | 285 | 100 % | 285 / 0 / 0 | – | 285 (100 %) |
| Tatra banka 2021 | 366 | 100 % | 333 / 32 / 0 | 3 znamienka, 1 × 1. 1. | 363 (99,2 %) |
| Tatra banka 2022 | 555 | 100 % | 511 / 23 / 0 | 12 znamienok, 21 × 1. 1. | 543 (97,8 %) |
| Tatra banka 2023 | 573 | 100 % | 556 / 17 / 0 | 1 znamienko | 572 (99,8 %) |
| Tatra banka 2024 | 567 | 100 % | 554 / 13 / 0 | – | 567 (100 %) |
| Tatra banka 2025 | 547 | 100 % | 488 / 59 / 0 | – | 547 (100 %) |
| VÚB 2021 | 422 | 100 % | 276 / 116 / **10** | 5 znamienok, 20 × 1. 1. | 407 (96,4 %) |
| VÚB 2022 v1 | 394 | 100 % | 318 / 76 / 0 | údaje o firme (nadpis v tagoch) | 394 (100 %) |
| VÚB 2022 | 394 | 100 % | 302 / 92 / 0 | – | 394 (100 %) |
| VÚB 2023 | 466 | 100 % | 466 / 0 / 0 | – | 466 (100 %) |
| VÚB 2024 | 436 | 100 % | 419 / 16 / 1** | – | 435 (99,8 %) |
| VÚB 2025 | 420 | 100 % | 420 / 0 / 0 | – | 420 (100 %) |

\* Údaj o základnom imaní v 365.bank 2023 má `decimals = -1`, preto ho kontrola s registrom RPO hlási ako nezhodu. Hodnota sedí.
\** Falošná nezhoda kontroly, pozri kap. 1.

**Ground truth z posledných podaní (14 správ): 5 978 čísel.** Žiadnu správu netreba vyradiť celú.

---

## 3. Nájdené chyby

### V tagoch (XBRL)

| Chyba | Kde | Počet | Dopad |
|---|---|---:|---|
| opačné znamienko oproti nasledujúcemu roku | 365.bank 2023, 2024 v1; Tatra 2021–2023; VÚB 2021 | 46 | hodnota má zlé znamienko, číslo vyraďujeme |
| `decimals = -1` pri číslach v tisícoch | 365.bank 2023 (všetky peňažné tagy) | 298 | tag tvrdí presnosť na desiatky eur, hodnota sedí |
| počiatočný stav ako okamih 1. 1. R namiesto 31. 12. R-1 | Tatra 2021, 2022; VÚB 2021 | 42 | hodnota sedí, ale pri hľadaní stavu k 31. 12. sa číslo nenájde |
| súčet nesedí | 365.bank 2025 (`FinancialLiabilitiesAtAmortisedCost`, rozdiel 10 tis. €) | 1 | rovnakú chybu hlási aj oficiálny validátor Arelle |
| nadpis kapitoly v tagoch s údajmi o firme | VÚB 2022 v1 | 6 | v oprave odstránené |

Kontrola znamienok potrebuje správu za nasledujúci rok. Pri správach za rok 2025 sa preto zatiaľ spustiť nedá.

### Vo vytlačenej správe (tag je správny)

| Chyba | Kde | Počet čísel |
|---|---|---:|
| výkaz ziskov a strát: oba stĺpce majú v hlavičke rok „2023“, prvý má byť „2024“ | 365.bank 2024, v1 aj oprava | 28 |
| porovnávací výkaz zmien vo vlastnom imaní: konečný stav má popis „31. december 2021“, obsahuje stav k 31. 12. 2020 | VÚB 2021 | 10 |

Tieto chyby našlo až porovnanie tagu s vytlačenou stranou. Validátor ich nájsť nemôže, lebo nekontroluje, čo je vytlačené okolo tagu.

### Štruktúra dokumentu

**Kód:** [`reports/esef.py`](../reports/esef.py): `document_structure`

| Banka | Čísla v HTML tabuľkách |
|---|---:|
| VÚB 2021, 2022 | 100 % |
| VÚB 2023–2025, Tatra banka, 365.bank, ČSOB | 0 % |

Väčšina ESEF správ je prevedená z PDF: čísla sú samostatne umiestnené na súradnice a tabuľka existuje len vizuálne. Z ESEF tak vieme **čo** číslo znamená (pojem, obdobie, jednotka) a po našom vytlačení aj **kde** je. Do ktorého **riadku a stĺpca** tabuľky patrí, ESEF nehovorí. To musí určiť rozpoznanie tabuľky z obrazu (OCR).

### Znamienko na strane a v XBRL

Pri 20–59 % čísel sa znamienko vytlačené na strane líši od znamienka hodnoty v XBRL, napríklad náklad je vytlačený v zátvorke, ale v XBRL je kladný. Ide o rozdielnu konvenciu prezentácie, nie o chybu. Pri porovnaní s OCR preto porovnávame číslice bez znamienka a znamienko overujeme zvlášť.

---

## 4. Čo z toho vyplýva

1. **ESEF je použiteľný ako ground truth pre 98,7 % čísel.** Netreba vyberať 40–50 ručne overených hodnôt.
2. Pre každé z týchto čísel máme: hodnotu, význam (pojem IFRS, obdobie, jednotka), stranu a presnú polohu, a pri 92 % aj potvrdený rok z hlavičky. Na tom sa dá merať OCR na všetkých úrovniach: poloha, prečítanie, priradenie k tabuľke a k riadku/stĺpcu.
3. Úroveň **riadok a stĺpec** ESEF neposkytuje. Je to miesto, kde OCR a rozpoznanie tabuliek pridáva informáciu, ktorú ESEF nemá.
4. Nájdené chyby ukazujú, že ESEF spĺňa formálne požiadavky, ale kontrola voči vytlačenej strane a voči ďalšiemu roku nachádza chyby, ktoré validátor neodhalí.
