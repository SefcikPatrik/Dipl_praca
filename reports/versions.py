"""Úloha 2: pôvodné (v1) a opravené (v2) podanie tej istej výročnej správy.

Otázka: vieme chyby, ktoré banka v oprave odstránila, nájsť automaticky už v pôvodnom podaní?

Postup:
  1. ROZDIEL v1 -> v2 (čo banka opravila) = správna odpoveď
       ESEF: porovnanie faktov podľa kľúča (koncept, obdobie, dimenzie):
         sign_flip       - rovnaké číslo, opačné znamienko
         value_change    - iné číslo
         concept_change  - rovnaké číslo za rovnaké obdobie, ale pod iným konceptom (zlý tag)
         removed / added - fakt len v v1 / len v v2 (added_zero = doplnené pomlčky "-")
         text_change     - iný text v textovom tagu
         + zmeny taxonómie: súčtové vzťahy (*_cal.xml), balance konceptov, súbory s popiskami
       PDF: porovnanie textu po stranách a nálezov kontrol dokumentu
  2. KONTROLY spustené len na v1 (bez znalosti v2):
       ESEF: reports/xbrl_checks.py (súčty, váhy, minulý rok, chýbajúce stĺpce, formát tagov, decimals, jazyk)
             + reports/entity_verify.py (údaje o firme vs. registre)
       PDF:  reports/document_checks.py (rok, návrh, audítor, povinné časti, IČO)
  3. VYHODNOTENIE: nález kontroly v v1 je správny (TP), ak sa daný fakt v v2 zmenil.
       precision = TP / počet faktov označených kontrolou
       recall    = počet zmenených faktov označených aspoň jednou kontrolou / počet zmenených faktov
     Pre PDF: nález "opravený" = je v v1 a v v2 už nie je.

Výstupy v results/reports/versions/:
  <pár>_changes.csv     - všetky zmeny v1 -> v2 (ESEF) s príznakom, či ich niektorá kontrola našla
  <pár>_issues_v1.csv   - nálezy kontrol v v1 s príznakom, či sa fakt v v2 zmenil
  evaluation.csv        - precision / recall po kontrolách a pároch
  pdf_pairs.csv         - páry PDF: nálezy kontrol v v1 a v v2

Spustenie:  .venv\\Scripts\\python -m reports.versions
"""
import difflib
import re
from pathlib import Path

import pandas as pd

from ocr.engines import ROOT
from reports.document_checks import check_pages, document_pages, pdf_pages
from reports.xbrl_checks import (KEY, concept_balances, esef_documents, load_facts, prior_document,
                                 read_calculations, run_checks)

OUT_DIR = ROOT / "results" / "reports" / "versions"


# ---------------------------------------------------------------- pary

def resubmitted() -> pd.DataFrame:
    """Dokumenty, ktoré boli podané viackrát (rovnaká banka, rok a typ správy)."""
    from reports.download import MANIFEST
    m = pd.read_csv(MANIFEST, dtype=str)
    m = m[m["organized_path"].notna()].copy()
    m["submission_no"] = m["submission_no"].astype(int)
    m["submissions_total"] = m["submissions_total"].astype(int)
    m["size"] = m["size"].astype(int)
    return m[m["submissions_total"] > 1]


def pairs() -> list[tuple[pd.Series, pd.Series]]:
    """(v1, v2) pre každý opakovane podaný dokument. Pri viacerých súboroch v jednom podaní
    berieme najväčší súbor rovnakého formátu (ESEF má prednosť pred PDF)."""
    out = []
    seen_sha = set()
    for _, g in resubmitted().groupby(["bank", "year", "report_type"]):
        first = g[g["submission_no"] == g["submission_no"].min()]
        last = g[g["submission_no"] == g["submission_no"].max()]
        esef = ["esef", "esef_nested"]
        if not first["format"].isin(esef).any() and last["format"].isin(esef).any():
            # v1 len PDF, v2 ESEF: banka opravila formát (výklad b - tá istá správa bez tagov a s tagmi)
            a = first.sort_values("size").iloc[-1]
            b = last[last["format"].isin(esef)].sort_values("size").iloc[-1]
            out.append((a, b))
            continue
        for fmt in (esef, ["pdf"]):
            a, b = first[first["format"].isin(fmt)], last[last["format"].isin(fmt)]
            if len(a) and len(b):
                a, b = a.sort_values("size").iloc[-1], b.sort_values("size").iloc[-1]
                if (a["sha256"], b["sha256"]) in seen_sha:     # VÚB 2022: RFS a konsolidovaná sú tie isté súbory
                    continue
                seen_sha.add((a["sha256"], b["sha256"]))
                out.append((a, b))
                break
    return out


# ---------------------------------------------------------------- ESEF: rozdiel verzií

def fact_changes(f1: pd.DataFrame, f2: pd.DataFrame) -> pd.DataFrame:
    """Zmeny faktov v1 -> v2; jeden riadok na zmenu, kľúč je (koncept, obdobie, dimenzie) z v1 (pri added z v2)."""
    rows = []
    n1 = f1[f1["numeric"] & f1["value"].notna()].drop_duplicates(KEY + ["value"])
    n2 = f2[f2["numeric"] & f2["value"].notna()].drop_duplicates(KEY + ["value"])
    v1 = n1.groupby(KEY)["value"].apply(frozenset).to_dict()
    v2 = n2.groupby(KEY)["value"].apply(frozenset).to_dict()

    only1 = {k: v for k, v in v1.items() if k not in v2}
    only2 = {k: v for k, v in v2.items() if k not in v1}
    for k in v1.keys() & v2.keys():
        if v1[k] == v2[k]:
            continue
        kind = "sign_flip" if v1[k] == frozenset(-x for x in v2[k]) else "value_change"
        rows.append({"change": kind, "concept": k[0], "period": k[1], "dimensions": k[2],
                     "v1": sorted(v1[k]), "v2": sorted(v2[k])})

    # koncept zmenený: rovnaká hodnota (nenulová), obdobie a dimenzie; v1 ju má pod konceptom A, v2 pod B
    by_value2 = {}
    for k, vals in only2.items():
        for v in vals:
            if v != 0:
                by_value2.setdefault((k[1], k[2], abs(v)), []).append(k)
    matched2 = set()
    for k, vals in only1.items():
        targets = {t for v in vals if v != 0 for t in by_value2.get((k[1], k[2], abs(v)), [])}
        if len(targets) == 1:
            t = targets.pop()
            matched2.add(t)
            rows.append({"change": "concept_change", "concept": k[0], "period": k[1], "dimensions": k[2],
                         "v1": sorted(vals), "v2": t[0]})
        else:
            rows.append({"change": "removed", "concept": k[0], "period": k[1], "dimensions": k[2],
                         "v1": sorted(vals), "v2": None})
    for k, vals in only2.items():
        if k in matched2:
            continue
        kind = "added_zero" if vals == frozenset({0.0}) else "added"
        rows.append({"change": kind, "concept": k[0], "period": k[1], "dimensions": k[2], "v1": None,
                     "v2": sorted(vals)})

    # textové fakty
    t1 = f1[~f1["numeric"]].drop_duplicates(KEY).set_index(KEY)["display_text"]
    t2 = f2[~f2["numeric"]].drop_duplicates(KEY).set_index(KEY)["display_text"]
    norm = lambda s: re.sub(r"\s+", " ", str(s)).strip()
    for k in t1.index.intersection(t2.index):
        if norm(t1[k]) != norm(t2[k]):
            rows.append({"change": "text_change", "concept": k[0], "period": k[1], "dimensions": k[2],
                         "v1": norm(t1[k])[:120], "v2": norm(t2[k])[:120]})
    for k in t1.index.difference(t2.index):
        rows.append({"change": "text_removed", "concept": k[0], "period": k[1], "dimensions": k[2],
                     "v1": norm(t1[k])[:120], "v2": None})
    for k in t2.index.difference(t1.index):
        rows.append({"change": "text_added", "concept": k[0], "period": k[1], "dimensions": k[2],
                     "v1": None, "v2": norm(t2[k])[:120]})
    return pd.DataFrame(rows, columns=["change", "concept", "period", "dimensions", "v1", "v2"])


def taxonomy_changes(p1: Path, p2: Path) -> dict:
    import zipfile
    c1, c2 = read_calculations(p1), read_calculations(p2)
    m = c1.merge(c2, on=["role", "parent", "child"], how="outer", suffixes=("_1", "_2"), indicator=True)
    b1, b2 = concept_balances(p1), concept_balances(p2)
    ext = {k for k in b1.keys() & b2.keys() if not k.startswith("ifrs-full:") and b1[k] != b2[k]}
    files = lambda p: {Path(n).name.split("-")[-1] for n in zipfile.ZipFile(p).namelist() if n.endswith(".xml")}
    return {"calc_arcs_v1": len(c1), "calc_arcs_v2": len(c2),
            "calc_arcs_removed": int((m["_merge"] == "left_only").sum()),
            "calc_arcs_added": int((m["_merge"] == "right_only").sum()),
            "calc_weights_changed": int(((m["_merge"] == "both") & (m["weight_1"] != m["weight_2"])).sum()),
            "extension_balance_changed": len(ext),
            "files_added": " ".join(sorted(files(p2) - files(p1)))}


# ---------------------------------------------------------------- ESEF: vyhodnotenie kontrol

ERROR_CHANGES = {"sign_flip", "value_change", "concept_change", "removed", "text_change", "text_removed"}


def evaluate_esef(a: pd.Series, b: pd.Series, docs: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, list[dict]]:
    p1, p2 = ROOT / a["organized_path"], ROOT / b["organized_path"]
    f1, f2 = load_facts(p1), load_facts(p2)
    changes = fact_changes(f1, f2)

    row = docs[docs["organized_path"] == a["organized_path"]].iloc[0]
    prior = prior_document(docs, row)
    following = prior_document(docs, row, +1)
    issues = run_checks(p1, prior, following)
    issues_v2 = run_checks(p2, prior, following)

    # nálezy overenia údajov o firme (entity_verify) - patria k textovým faktom s údajmi o firme
    ev = ROOT / "results" / "reports" / "entity_verify" / "checks.csv"
    if ev.exists():
        from reports.esef import ENTITY_CONCEPTS
        field_to_concept = {v: k for k, v in ENTITY_CONCEPTS.items()} | {"legal_form": "ifrs-full:LegalFormOfEntity"}
        e = pd.read_csv(ev)
        e = e[(e["document"] == p1.stem) & (e["status"] == "mismatch") & e["field"].isin(field_to_concept)]
        for r in e.itertuples():
            issues.loc[len(issues)] = {"check": f"register_{r.field}", "concept": field_to_concept[r.field],
                                       "period": "", "dimensions": "", "message": f"{r.register}: {r.register_value}"}

    changed = changes[changes["change"].isin(ERROR_CHANGES)]
    added = changes[changes["change"].isin({"added", "added_zero"})]
    changed_keys = set(map(tuple, changed[KEY].values))
    changed_concepts = set(changed["concept"])
    added_keys = set(map(tuple, added[KEY].values))

    issues["also_in_v2"] = issues.apply(
        lambda i: ((issues_v2["check"] == i["check"]) & (issues_v2["concept"] == i["concept"])
                   & (issues_v2["period"] == i["period"]) & (issues_v2["dimensions"] == i["dimensions"])
                   & (issues_v2["message"] == i["message"] if not i["concept"] else True)).any(), axis=1)

    def hit(i) -> bool:
        if not i["concept"]:                        # nález o celom dokumente (jazyk, LEI...): opravený v v2?
            return not i["also_in_v2"]
        if i["check"] == "missing_member":
            return (i["concept"], i["period"], i["dimensions"]) in added_keys
        if not i["period"]:                         # nález na úrovni konceptu (váhy, register, ...)
            return i["concept"] in changed_concepts
        return (i["concept"], i["period"], i["dimensions"]) in changed_keys

    issues["changed_in_v2"] = issues.apply(hit, axis=1)

    # ktoré zmeny našla aspoň jedna kontrola
    def found_by(c):
        k = (c["concept"], c["period"], c["dimensions"])
        if c["change"] in ("added", "added_zero"):
            m = issues[(issues["check"] == "missing_member") & (issues["concept"] == k[0]) & (issues["period"] == k[1])
                       & (issues["dimensions"] == k[2])]
        else:
            m = issues[((issues["concept"] == k[0]) & (issues["period"] == k[1]) & (issues["dimensions"] == k[2]))
                       | ((issues["concept"] == k[0]) & (issues["period"] == ""))]
            m = m[m["check"] != "missing_member"]
        return " ".join(sorted(set(m["check"])))
    changes["found_by"] = changes.apply(found_by, axis=1) if len(changes) else []

    pair = f"{a['bank']}_{a['year']}"
    evaluation = []
    for check, g in issues.groupby("check"):
        flagged = g.drop_duplicates(["concept", "period", "dimensions"])
        evaluation.append({"pair": pair, "check": check, "flagged": len(flagged),
                           "true_positive": int(flagged["changed_in_v2"].sum()),
                           "precision": flagged["changed_in_v2"].mean(),
                           "fixed_in_v2": int((~flagged["also_in_v2"]).sum())})
    for kind, g in changes.groupby("change"):
        evaluation.append({"pair": pair, "check": f"RECALL:{kind}", "flagged": len(g),
                           "true_positive": int((g["found_by"] != "").sum()),
                           "precision": (g["found_by"] != "").mean()})
    return changes, issues, evaluation


# ---------------------------------------------------------------- PDF páry

def evaluate_pdf(a: pd.Series, b: pd.Series) -> dict:
    p1, p2 = ROOT / a["organized_path"], ROOT / b["organized_path"]
    pages1, pages2 = pdf_pages(p1), pdf_pages(p2)
    i1 = {i["check"] for i in check_pages(pages1, int(a["year"]), a["ico"].zfill(8))}
    i2 = {i["check"] for i in check_pages(pages2, int(b["year"]), b["ico"].zfill(8))}
    lines1 = [l for p in pages1 for l in p.splitlines() if l.strip()]
    lines2 = [l for p in pages2 for l in p.splitlines() if l.strip()]
    ratio = difflib.SequenceMatcher(None, lines1, lines2, autojunk=False).ratio() if len(lines1) * len(lines2) < 4e8 else None
    changed_pages = sum(1 for x, y in zip(pages1, pages2) if x != y) + abs(len(pages1) - len(pages2))
    return {"pair": f"{a['bank']}_{a['year']}", "v1": p1.stem, "v2": p2.stem,
            "same_file": a["sha256"] == b["sha256"], "pages_v1": len(pages1), "pages_v2": len(pages2),
            "changed_pages": changed_pages, "text_similarity": round(ratio, 3) if ratio is not None else None,
            "issues_v1": " ".join(sorted(i1)), "issues_v2": " ".join(sorted(i2)),
            "fixed": " ".join(sorted(i1 - i2)), "new_in_v2": " ".join(sorted(i2 - i1))}


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    docs = esef_documents()
    docs["year"] = docs["year"].astype(int)
    evaluation, pdf_rows, summary = [], [], []
    for a, b in pairs():
        name = f"{a['bank']}_{a['year']}_{Path(a['organized_path']).stem.split('_')[-1]}"
        if a["format"] == "pdf" and b["format"] != "pdf":
            from reports.document_checks import check_format
            found = [i["check"] for i in check_format(a)]
            pdf_rows.append({"pair": f"{a['bank']}_{a['year']}", "v1": Path(a["organized_path"]).stem,
                             "v2": Path(b["organized_path"]).stem, "issues_v1": " ".join(found), "issues_v2": "",
                             "fixed": " ".join(found), "note": f"format pdf -> {b['format']} ({a['report_type']})"})
            print(f"FMT  {a['bank']}_{a['year']}: PDF -> ESEF", flush=True)
            continue
        if a["format"] == "pdf":
            r = evaluate_pdf(a, b)
            pdf_rows.append(r)
            print(f"PDF  {r['pair']:14s} {r['pages_v1']:4d}->{r['pages_v2']:4d} str. opravené: {r['fixed'] or '-'}", flush=True)
            continue
        changes, issues, ev = evaluate_esef(a, b, docs)
        changes.to_csv(OUT_DIR / f"{name}_changes.csv", index=False, encoding="utf-8")
        issues.to_csv(OUT_DIR / f"{name}_issues_v1.csv", index=False, encoding="utf-8")
        evaluation += ev
        tax = taxonomy_changes(ROOT / a["organized_path"], ROOT / b["organized_path"])
        summary.append({"pair": name, **changes["change"].value_counts().to_dict(), **tax})
        print(f"ESEF {name}: {changes['change'].value_counts().to_dict()} {tax}", flush=True)

    pd.DataFrame(evaluation).to_csv(OUT_DIR / "evaluation.csv", index=False, encoding="utf-8")
    pd.DataFrame(pdf_rows).to_csv(OUT_DIR / "pdf_pairs.csv", index=False, encoding="utf-8")
    pd.DataFrame(summary).fillna(0).to_csv(OUT_DIR / "esef_pairs.csv", index=False, encoding="utf-8")
    print("\n" + pd.DataFrame(evaluation).round(3).to_string())


if __name__ == "__main__":
    main()
