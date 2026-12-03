# Overenie údajov voči verejným registrom

Porovnávané čísla pochádzajú z XBRL tagov ESEF správ, nie z OCR.

| Zdroj | Čo sa porovnáva | Výsledok |
|---|---|---|
| Register právnických osôb (RPO) | základné imanie ku dňu správy | zhoda v 20 z 21 správ; jediná nezhoda je chyba v správe 365.bank 2023 (`decimals = -1`) |
| RÚZ, výkaz vybraných údajov banky | 10 hlavných položiek súvahy a výsledovky | zhoda v 140 zo 150 prípadov, pri VÚB 60 zo 60 |
| GLEIF | názov, adresa, LEI | pozri [03_esef_ground_truth.md](03_esef_ground_truth.md) |
| Finančná správa | daň z príjmov z daňového priznania | blízke, ale nie zhodné hodnoty |

## Poznámky k zdrojom

- **RPO** je nezávislý zdroj. Uchováva históriu zmien základného imania, takže hodnota sa dá porovnať k dátumu správy.
- **Výkaz vybraných údajov** podáva tá istá banka z tých istých účtovných dát. Zhoda potvrdzuje konzistenciu podaní, nie pravdivosť údajov.
  - Rozdiely vznikajú z odlišnej definície riadkov.
  - Napríklad daň vo výkaze zahŕňa od roku 2024 aj osobitný odvod bánk.
- **Finančná správa** je jediný nájdený zdroj finančného údaja, ktorý nepochádza z účtovníctva banky.
  - Pri Tatra banke za rok 2025 uvádza 69,7 mil. €, výročná správa 78,5 mil. €.
  - Pravdepodobnou príčinou je, že daňové priznanie sa týka samotnej banky, kým výročná správa je konsolidovaná. Zatiaľ to nie je overené.
