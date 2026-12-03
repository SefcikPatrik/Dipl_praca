"""Krok 3b: vyhodnotenie rozpoznávania tabuliek pomocou textovej vrstvy PDF a XBRL tagov.

Ručnú anotáciu tabuliek nepotrebujeme:
  * SKUTOČNÁ ŠTRUKTÚRA - z textovej vrstvy vytlačeného PDF poznáme presnú polohu každého čísla.
      dve čísla sú v tom istom riadku  <=> majú rovnakú zvislú polohu (stred, tolerancia 3 body)
      dve čísla sú v tom istom stĺpci  <=> sú zarovnané (pravý okraj alebo stred, tolerancia 4 body)
  * VÝZNAM - z XBRL tagu vieme koncept, obdobie a presnú hodnotu čísla.

Jednotky hodnotenia sú tagované čísla (aspoň 3 číslice), ktoré sa na strane vyskytujú práve raz
(pri opakovanom čísle by nebolo jasné, ktorý výskyt je ktorý).

Pre každú metódu:
  tables         - počet nájdených tabuliek
  located        - podiel čísel, ktoré ležia v niektorej bunke rozpoznanej tabuľky
  text_exact     - podiel čísel, ktorých bunka obsahuje presne správne číslo (štruktúra + OCR)
  row_f1/col_f1  - párová F1: pre každý pár čísel porovnáme "rovnaký riadok / stĺpec podľa metódy"
                   so skutočnosťou z PDF (čísla mimo tabuliek sa počítajú ako samostatné riadky/stĺpce)
  period_purity  - podiel čísel, ktorých obdobie (z tagu) sa zhoduje s väčšinovým obdobím ich stĺpca

Výstupy v results/reports/tables/<dokument>/:
  eval_units_<metóda>.csv - každé číslo: tag (koncept, obdobie, hodnota) + bunka metódy (= zosúladenie)
  eval_summary.csv        - súhrn metód

Spustenie:  .venv\\Scripts\\python -m reports.table_eval --bank tatra --year 2024
"""
import argparse
import itertools
import json
import re
from collections import Counter

import pandas as pd
import pymupdf

from reports.compare_ocr_tags import MIN_DIGITS, number_pattern
from reports.esef import load_package, parse_facts
from reports.table_extract import OUT_DIR, ROOT, chosen_pages, document_dir

ROW_TOL = 3.0   # body
COL_TOL = 4.0


def find_units(page: pymupdf.Page, numeric: pd.DataFrame) -> pd.DataFrame:
    """Tagované čísla, ktoré sú na strane práve raz, s ich presnou polohou z textovej vrstvy."""
    units = []
    for display, group in numeric.groupby("display_text"):
        # číslo nesmie byť časťou väčšieho čísla: "1 549" v "11 549", ani "143" v "757 143" či "143 116"
        body = number_pattern(display).pattern
        pattern = re.compile(r"(?<!\d )" + body + r"(?! \d{3}(?!\d))")
        hits = []
        for rect in page.search_for(display):
            # search_for hľadá aj podreťazce, preto overíme okolie nálezu
            around = page.get_textbox(rect + (-6, 0, 6, 0))
            if pattern.search(re.sub(r"\s+", " ", around)):
                hits.append(rect)
        if len(hits) != 1:
            continue
        rect = hits[0]
        fact = group.iloc[0]
        units.append({
            "display_text": display, "concept": fact.concept, "period": fact.period,
            "dimensions": fact.dimensions, "value": fact.value,
            "x0": rect.x0, "y0": rect.y0, "x1": rect.x1, "y1": rect.y1,
            "xc": (rect.x0 + rect.x1) / 2, "yc": (rect.y0 + rect.y1) / 2,
        })
    return pd.DataFrame(units)


def locate(units: pd.DataFrame, tables: list[dict]) -> pd.DataFrame:
    """Každému číslu priradí bunku metódy, v ktorej leží jeho stred."""
    rows = []
    for u in units.itertuples():
        hit = None
        for t_idx, table in enumerate(tables):
            for cell in table["cells"]:
                b = cell.get("bbox")
                if b and b[0] - 1 <= u.xc <= b[2] + 1 and b[1] - 1 <= u.yc <= b[3] + 1:
                    hit = (t_idx, cell)
                    break
            if hit:
                break
        if hit is None:
            # metóda bez súradníc buniek (alebo číslo mimo buniek): skúsime nájsť bunku podľa textu
            pattern = number_pattern(u.display_text)
            matches = [(t, c) for t, table in enumerate(tables) for c in table["cells"] if pattern.search(c["text"])]
            if len(matches) == 1:
                hit = matches[0]
        t_idx, cell = hit if hit else (None, None)
        rows.append({
            "table": t_idx, "row": cell["row"] if cell else None, "col": cell["col"] if cell else None,
            "cell_text": cell["text"] if cell else None,
            "text_exact": bool(cell and number_pattern(u.display_text).search(cell["text"])),
        })
    return pd.concat([units.reset_index(drop=True), pd.DataFrame(rows)], axis=1)


def pair_f1(df: pd.DataFrame, truth_same, pred_key) -> float:
    tp = fp = fn = 0
    for a, b in itertools.combinations(df.itertuples(), 2):
        truth = truth_same(a, b)
        ka, kb = pred_key(a), pred_key(b)
        pred = ka is not None and ka == kb
        tp += truth and pred
        fp += pred and not truth
        fn += truth and not pred
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def same_row(a, b):
    return abs(a.yc - b.yc) < ROW_TOL


def same_col(a, b):
    return abs(a.x1 - b.x1) < COL_TOL or abs(a.xc - b.xc) < COL_TOL


def row_key(u):
    return None if pd.isna(u.table) else (u.page, int(u.table), int(u.row))


def col_key(u):
    return None if pd.isna(u.table) or pd.isna(u.col) else (u.page, int(u.table), int(u.col))


def period_purity(df: pd.DataFrame) -> float:
    located = df.dropna(subset=["table", "col"])
    if located.empty:
        return float("nan")
    ok = 0
    for _, group in located.groupby(["page", "table", "col"]):
        ok += Counter(group["period"]).most_common(1)[0][1]
    return ok / len(located)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", required=True)
    ap.add_argument("--year", required=True)
    args = ap.parse_args()

    doc_dir = document_dir(args.bank, args.year)
    package = next((ROOT / "data" / "reports" / "esef_tagged" / args.bank).glob(f"{doc_dir.name}.*"))
    facts = parse_facts(load_package(package))
    numeric = facts[facts["numeric"] & (facts["display_text"].str.count(r"\d") >= MIN_DIGITS)]

    pdf = pymupdf.open(doc_dir / "rendered.pdf")
    pages = chosen_pages(doc_dir)
    units = {p: find_units(pdf[p - 1], numeric).assign(page=p) for p in pages}
    total = sum(len(u) for u in units.values())
    print(f"{doc_dir.name}: {len(pages)} strán, {total} jednoznačne umiestnených tagovaných čísel")

    tables_root = OUT_DIR / doc_dir.name
    summary = []
    for method_dir in sorted(d for d in tables_root.iterdir() if d.is_dir()):
        parts, n_tables, seconds = [], 0, 0.0
        for p in pages:
            data = json.loads((method_dir / f"page_{p}.json").read_text(encoding="utf-8"))
            n_tables += len(data["tables"])
            seconds += data["seconds"]
            parts.append(locate(units[p], data["tables"]))
        df = pd.concat(parts, ignore_index=True)
        df.to_csv(tables_root / f"eval_units_{method_dir.name}.csv", index=False, encoding="utf-8")

        # páry hodnotíme v rámci strany (čísla z rôznych strán nikdy nie sú v tom istom riadku)
        row_f1 = sum(pair_f1(g, same_row, row_key) * len(g) for _, g in df.groupby("page")) / len(df)
        col_f1 = sum(pair_f1(g, same_col, col_key) * len(g) for _, g in df.groupby("page")) / len(df)
        summary.append({
            "method": method_dir.name, "tables": n_tables,
            "located": df["table"].notna().mean(), "text_exact": df["text_exact"].mean(),
            "row_f1": row_f1, "col_f1": col_f1, "period_purity": period_purity(df),
            "seconds_per_page": seconds / len(pages),
        })

    s = pd.DataFrame(summary).set_index("method").sort_values("text_exact", ascending=False)
    s.to_csv(tables_root / "eval_summary.csv", encoding="utf-8")
    print(s.round(3).to_string())


if __name__ == "__main__":
    main()
