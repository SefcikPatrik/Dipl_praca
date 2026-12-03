# Meranie OCR na štyroch úrovniach

## Zhrnutie

- **Dáta:** čísla z ESEF, ktoré prešli kontrolou kvality (14 posledných podaní, 92 strán). Hodnotíme **4 307 rôznych čísel**. Pomlčky a čísla tagované viackrát na tom istom mieste počítame raz.
- **Enginy** sú v pevnej konfigurácii:
  - Tesseract A: predvolené nastavenie;
  - Tesseract B: anglický model + odstránenie čiar;
  - Surya.
- **Surya je najlepšia na každej úrovni.** Číslo na správnom mieste, so správnou hodnotou a v správnom riadku má **97,7 %** čísel. Pri Tesseracte A je to 84,8 %, pri Tesseracte B 90,4 %.
- **Rozdiel medzi enginmi vzniká hlavne na úrovniach 1 a 3, teda pri nájdení a prečítaní čísla.** Keď je číslo prečítané, zaradenie do riadku a stĺpca je spoľahlivé pri všetkých troch enginoch (97–100 %).
- **Rozpoznanie tabuliek modelom Surya je horšie ako jednoduché zarovnanie podľa polohy.** V hustých tabuľkách zlučuje susedné riadky.

## Úrovne a ako ich meriame

**Kód:** [`reports/ocr_levels.py`](../reports/ocr_levels.py)
- dáta: `load_units` (overené čísla z ESEF, deduplikácia podľa polohy)
- OCR: `tesseract_page`, `run_tesseract` (Tesseract A a B), `run_surya_ocr` (Surya)
- tabuľky: `run_surya_tables` (model rozloženia a model tabuliek Surya)
- vyhodnotenie: `analyze`

Správnu odpoveď poznáme z ESEF: presnú polohu čísla na strane, hodnotu, pojem a obdobie.

| Úroveň | Otázka | Meranie | Funkcia |
|---|---|---|---|
| 1. poloha | Našlo OCR číslo na správnom mieste? | Na mieste tagu je text z OCR. Presnosť polohy meriame ako prekrytie obdĺžnikov (IoU). | `match`, `iou` |
| 2. tabuľka | Leží číslo v nájdenej tabuľke? | Stred čísla leží v tabuľke, ktorú našiel model rozloženia strany. | `table_structure` |
| 3. hodnota | Prečítalo správne číslice? | Číslice z OCR = číslice tagu, bez medzier a znamienka. | `analyze` |
| 4. riadok a stĺpec | Zaradilo číslo do správneho riadku a stĺpca? | Skutočný riadok a stĺpec určujú presné polohy tagov. Porovnávame dvojice čísel: ak sú naozaj v jednom riadku, zaradila ich tam aj metóda? Výsledok je párová F1. Okrem toho meriame, pri koľkých číslach metóda zaradila do riadku presne tie čísla, ktoré v ňom sú. | `pair_counts`, `same_row`, `same_col`, `f1`, `row_ok` |

**Riadky a stĺpce určujeme dvoma spôsobmi:**
- **zarovnanie:** z výstupu OCR; čísla v rovnakej výške tvoria riadok, čísla s rovnakým pravým okrajom tvoria stĺpec. Dá sa použiť s každým enginom. Funkcie `number_tokens` (spojenie skupín číslic do čísla), `chain_clusters`, `align_structure`.
- **model tabuliek Surya:** model rozloženia nájde tabuľky a model tabuliek určí riadky, stĺpce a bunky. Funkcie `run_surya_tables`, `table_structure`.

## Výsledky

| | Tesseract A | Tesseract B | Surya + zarovnanie | Surya + model tabuliek |
|---|---:|---:|---:|---|
| **1. poloha:** číslo nájdené | 90,1 % | 93,9 % | **99,9 %** | 99,9 % |
| presnosť polohy (priemerné IoU) | 0,66 | 0,65 | 0,70 | 0,70 |
| **2. tabuľka:** číslo v nájdenej tabuľke | – | – | – | 99,6 % |
| **3. hodnota:** presne prečítané | 85,3 % | 90,5 % | **97,9 %** | 97,9 % |
| 95 % CI | 84,3–86,4 % | 89,6–91,4 % | 97,4–98,3 % | 97,4–98,3 % |
| znaková chybovosť (CER) | 12,2 % | 7,9 % | 1,8 % | 1,8 % |
| presne prečítané, ak je číslo nájdené | 94,7 % | 96,4 % | 98,0 % | 98,0 % |
| **4. riadok:** párová F1 | 0,995 | 0,998 | **0,999** | 0,958 |
| **4. stĺpec:** párová F1 | 0,976 | 0,977 | 0,982 | **0,998** |
| riadok presne správny, ak je číslo nájdené | 97,6 % | 99,1 % | **99,5 %** | 94,8 % |
| **všetky úrovne:** nájdené, prečítané, riadok správny | 84,8 % | 90,4 % | **97,7 %** | 93,3 % |

Tesseract tabuľky nehľadá, preto pri ňom úroveň 2 nemeriame.

### Podľa bánk (podiel čísel s presne prečítanou hodnotou)

| Banka | Čísel | Tesseract A | Tesseract B | Surya |
|---|---:|---:|---:|---:|
| 365.bank | 812 | 43,3 % | 78,2 % | 91,9 % |
| ČSOB | 276 | 85,9 % | 96,7 % | 100 % |
| Tatra banka | 1 709 | 95,7 % | 89,4 % | 98,7 % |
| VÚB | 1 510 | 96,2 % | 97,3 % | 99,8 % |

## Čo z toho vyplýva

1. **Úroveň 1 (poloha):** Tesseract A nenájde 10 % čísel. Takmer všetky sú v 365.bank, kde pre rastrové pozadie tabuliek nenájde 48 % čísel. Tesseract B vďaka odstráneniu čiar nájde v 365.bank 89 % čísel. Surya nájde 99,9 % čísel.
2. **Úroveň 3 (hodnota):** keď už Tesseract číslo nájde, prečíta ho správne v 95–96 % prípadov. Väčšina jeho chýb teda vzniká tým, že číslo vôbec nenájde.
3. **Tesseract B pri Tatra banke:** výsledok je horší ako pri A (89,4 % oproti 95,7 %), lebo odstránenie čiar tam zmaže časť čísel. Toto je hlavná slabina B a potvrdzuje výhradu z výberu nastavení.
4. **Úroveň 4 (riadok a stĺpec):** jednoduché zarovnanie podľa polohy stačí na výkazy všetkých štyroch bánk. Pri nájdených číslach má 97,6–99,5 % riadkov presne správnych.
5. **Model tabuliek Surya** určuje stĺpce lepšie (F1 0,998), ale riadky horšie (0,958). Pri 365.bank 2025 všetkých 101 jeho chýb v riadkoch vzniklo zlúčením dvoch susedných riadkov do jedného. Pre výkazy bánk je preto lepšie čítať text Suryou a riadky a stĺpce určiť podľa zarovnania.
6. **Najlepšia kombinácia je Surya + zarovnanie:** 97,7 % čísel je nájdených, správne prečítaných a v správnom riadku.

## Obmedzenia

- **Dokumenty sú vytlačené z XHTML, nie naskenované.** Na skenoch budú výsledky horšie.
- **Úroveň 2 je zjednodušená.** ESEF neuvádza hranice tabuliek, preto vieme overiť len to, že číslo leží v niektorej nájdenej tabuľke, nie že v tej správnej.
- **Riadok a stĺpec meriame podľa polohy, nie podľa významu.** Z ESEF nevieme priamo, ku ktorej hlavičke stĺpca číslo patrí. Skúšali sme aj kontrolu, či stĺpec obsahuje len jedno obdobie. Nie je však použiteľná, lebo vo výkaze zmien vo vlastnom imaní a vo výkaze peňažných tokov stĺpec oprávnene obsahuje viac období.
- **Pri Surya polohu slova v riadku odhadujeme** podľa poradia znakov, lebo Surya vracia presnú polohu len pre celý riadok.
- **Nastavenie Tesseractu B sme vyberali na prekrývajúcich sa stranách**, preto môže byť jeho výsledok mierne nadhodnotený.
