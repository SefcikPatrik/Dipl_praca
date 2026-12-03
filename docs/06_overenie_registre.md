# Overenie údajov voči verejným registrom

Porovnávané čísla pochádzajú z XBRL tagov ESEF správ, nie z OCR.

| Zdroj | Čo sa porovnáva | Výsledok | Kód |
|---|---|---|---|
| Register právnických osôb (RPO) | základné imanie ku dňu správy | zhoda v 20 z 21 správ; jediná nezhoda je chyba v správe 365.bank 2023 (`decimals = -1`) | [`entity_verify.py`](../reports/entity_verify.py): `issued_capital`, `verify`; [`apis.py`](../reports/apis.py): `rpo_entity`, `valid_at` |
| RÚZ, výkaz vybraných údajov banky | 10 hlavných položiek súvahy a výsledovky | zhoda v 140 zo 150 prípadov, pri VÚB 60 zo 60 | [`ruz_statements.py`](../reports/ruz_statements.py): `parse_statement`, `esef_values`, `compare`, `special_levy` |
| GLEIF | názov, adresa, LEI | pozri [03_esef_ground_truth.md](03_esef_ground_truth.md) | [`entity_verify.py`](../reports/entity_verify.py): `verify`, `gleif_parent_check`; [`apis.py`](../reports/apis.py): `gleif_record`, `gleif_relationship` |
| Finančná správa | daň z príjmov z daňového priznania | blízke, ale nie zhodné hodnoty | ručné porovnanie, bez kódu |

## Poznámky k zdrojom

- **RPO** je nezávislý zdroj. Uchováva históriu zmien základného imania, takže hodnota sa dá porovnať k dátumu správy.
- **Výkaz vybraných údajov** podáva tá istá banka z tých istých účtovných dát. Zhoda potvrdzuje konzistenciu podaní, nie pravdivosť údajov.
  - Rozdiely vznikajú z odlišnej definície riadkov.
  - Napríklad daň vo výkaze zahŕňa od roku 2024 aj osobitný odvod bánk.
- **Finančná správa** je jediný nájdený zdroj finančného údaja, ktorý nepochádza z účtovníctva banky.
  - Pri Tatra banke za rok 2025 uvádza 69,7 mil. €, výročná správa 78,5 mil. €.
  - Pravdepodobnou príčinou je, že daňové priznanie sa týka samotnej banky, kým výročná správa je konsolidovaná. Zatiaľ to nie je overené.
