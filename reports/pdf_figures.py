"""Kľúčové čísla z PDF bez tagov a ich overenie bez registra: súvahová rovnica.

V PDF nevieme, čo číslo znamená (chýba tag). Pre súvahu však platí rovnica
    AKTÍVA SPOLU = ZÁVÄZKY A VLASTNÉ IMANIE SPOLU (= PASÍVA SPOLU)
ktorú vieme overiť len z textu. Postup:
  1. text strany poskladáme do riadkov podľa súradníc slov (PyMuPDF get_text("words")) - popis a čísla
     sú v PDF často samostatné textové bloky, ale ležia na tej istej výške
  2. hľadáme riadky s popisom "aktíva spolu / celkom" a "záväzky a vlastné imanie spolu / pasíva celkom"
     (aj obrátené poradie "spolu aktíva" a anglické "total assets")
  3. z riadku vezmeme prvé dve čísla (bežné a minulé obdobie)
  4. strana, kde sa aktíva = pasíva, je súvaha; rovnica platí = čísla sme prečítali správne

Ak k PDF existuje ESEF verzia tej istej správy, porovnáme aj s tagom ifrs-full:Assets (presnosť extrakcie).

Spustenie (všetky PDF s textovou vrstvou):  .venv\\Scripts\\python -m reports.pdf_figures
"""
import re
from collections import defaultdict
from pathlib import Path

import pandas as pd
import pymupdf

from ocr.engines import ROOT

OUTPUT = ROOT / "results" / "reports" / "pdf_balance.csv"
EXCLUDE = r"finančn|rizik|podsúvah|vážen|zabezpeč|derivát|daňov|ostatn|financial|risk|off-balance|weighted|other"
ASSETS = re.compile(r"^((aktíva|majetok) (spolu|celkom)|(spolu|celkom|celkové) (aktíva|majetok)|total assets)\b")
LIAB_EQUITY = re.compile(r"^((záväzky a vlastné imanie|vlastné imanie a záväzky|pasíva a vlastné imanie|pasíva) "
                         r"(spolu|celkom)|(spolu|celkom|celkové) (záväzky a vlastné imanie|pasíva)|"
                         r"total liabilities and (shareholders' )?equity)\b")
NUMBER = re.compile(r"(?<![\d,.])\(?\d{1,3}(?:[  ]\d{3})+\)?(?![\d,])")


COLUMN_GAP = 6.0         # bodov: väčšia medzera medzi slovami = iný stĺpec (medzera v "1 234" má ~2-3 body)


def join_words(words: list[tuple[float, float, str]], gap: float = COLUMN_GAP) -> str:
    """Slová jedného riadku (x0, x1, text) zľava doprava; medzi stĺpce vloží ' | ',
    aby sa dve susedné čísla ("599 653" a "548 935") nespojili do jedného."""
    out, prev_x1 = [], None
    for x0, x1, w in sorted(words):
        if prev_x1 is not None:
            out.append(" | " if x0 - prev_x1 > gap else " ")
        out.append(w)
        prev_x1 = x1
    return "".join(out)


def page_lines(page: pymupdf.Page) -> list[str]:
    """Slová strany zoskupené do riadkov podľa zvislej polohy (tolerancia 3 body), zľava doprava."""
    rows = defaultdict(list)
    for x0, y0, x1, y1, word, *_ in page.get_text("words"):
        rows[round((y0 + y1) / 2 / 3)].append((x0, x1, word))
    return [join_words(v) for _, v in sorted(rows.items())]


def to_number(text: str) -> float:
    value = float(re.sub(r"[^\d]", "", text))
    return -value if text.startswith("(") else value


def find_totals(lines: list[str]) -> dict:
    found = {}
    for line in lines:
        low = re.sub(r"\s*\|\s*", " ", line).lower().strip()
        if re.search(EXCLUDE, low.split("/")[0]):
            continue
        for key, pattern in (("assets", ASSETS), ("liab_equity", LIAB_EQUITY)):
            if key not in found and pattern.search(low):
                numbers = NUMBER.findall(line)
                if numbers:
                    found[key] = [to_number(n) for n in numbers[:2]]
    return found


def balance_totals(path: Path) -> dict:
    """Prvá strana, kde aktíva = pasíva (súvaha); inak prvá strana s oboma riadkami."""
    candidates = []
    with pymupdf.open(path) as doc:
        for i, page in enumerate(doc):
            totals = find_totals(page_lines(page))
            if "assets" in totals and "liab_equity" in totals:
                ok = totals["assets"][0] == totals["liab_equity"][0]
                candidates.append({"page": i + 1, "assets": totals["assets"][0],
                                   "assets_prior": totals["assets"][1] if len(totals["assets"]) > 1 else None,
                                   "liab_equity": totals["liab_equity"][0], "identity_ok": ok})
                if ok:
                    return candidates[-1] | {"candidates": len(candidates)}
    if candidates:
        return candidates[0] | {"candidates": len(candidates)}
    return {"page": None, "identity_ok": None, "candidates": 0}


def esef_assets(bank: str, year: str) -> dict:
    """Celkové aktíva z tagov ESEF tej istej banky a roku (koniec obdobia, bez dimenzií)."""
    out = {}
    for f in (ROOT / "results" / "reports" / "facts").glob(f"{bank}_{year}_*.csv"):
        facts = pd.read_csv(f)
        a = facts[(facts["concept"] == "ifrs-full:Assets") & facts["dimensions"].isna() & (facts["period"] == f"{year}-12-31")]
        out.update({float(v) for v in a["value"]} and {f.stem: sorted({float(v) for v in a["value"]})})
    return out


def main():
    from reports.download import MANIFEST
    m = pd.read_csv(MANIFEST, dtype=str)
    m = m[m["format"].eq("pdf") & m["organized_path"].notna()]
    rows = []
    for row in m.itertuples():
        path = ROOT / row.organized_path
        r = {"document": path.stem, "bank": row.bank, "year": row.year, **balance_totals(path)}
        # porovnanie s ESEF: čísla v PDF sú zvyčajne v tisícoch eur, tag je v eurách (s mierkou)
        tags = esef_assets(row.bank, row.year)
        if tags and r.get("assets"):
            values = {v for vs in tags.values() for v in vs}
            r["esef_assets"] = " ".join(f"{v:.0f}" for v in sorted(values))
            r["matches_esef"] = any(abs(r["assets"] * k - v) < 0.5 * k for v in values for k in (1, 1000, 1_000_000))
        rows.append(r)
        print(f"{path.stem:55s} strana={r['page']} rovnica={r['identity_ok']} ESEF={r.get('matches_esef', '')}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUTPUT, index=False, encoding="utf-8")
    print(f"\nPDF: {len(df)}, súvaha nájdená: {df['page'].notna().sum()}, rovnica platí: {(df['identity_ok'] == True).sum()}")
    if "matches_esef" in df:
        e = df[df["matches_esef"].notna()]
        print(f"S ESEF verziou: {len(e)}, celkové aktíva sa zhodujú s tagom: {int(e['matches_esef'].sum())}")


if __name__ == "__main__":
    main()
