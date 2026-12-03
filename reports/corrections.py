"""Úloha 2, pokračovanie: čo presne banka v oprave zmenila a či vieme opravu navrhnúť automaticky.

Pre každý pár ESEF (v1 pôvodná, v2 opravená) a každú zmenu v1 -> v2 (reports/versions.fact_changes):
  1. NÁVRH OPRAVY len z v1 a z iných správ tej istej banky (bez znalosti v2):
       číselný fakt  - nasledujúca správa (jej stĺpec "minulý rok"), potom minuloročná správa:
                         * rovnaký kľúč s inou hodnotou       -> navrhneme túto hodnotu (napr. opačné znamienko)
                         * hodnota pod jediným iným konceptom -> navrhneme tento koncept
                       chýbajúci stĺpec vo výkaze zmien VI (check_missing_members) -> navrhneme hodnotu 0
                       pomlčka otagovaná v inej správe banky, ktorá v v1 chýba (propose_missing_zeros) -> 0
       údaj o firme  - text tagu bez nadpisov kapitol (elementy h1-h6 vnútri tagu)
       jazyk         - xml:lang="sk"
  2. POROVNANIE návrhu s v2:
       correct        - v2 má presne navrhnutý fakt (koncept, obdobie, dimenzie, hodnota) / text
       value_only     - hodnota sedí, ale banka ju dala pod iný koncept, než sme navrhli
       wrong          - v2 má niečo iné
       no_proposal    - návrh sa nedá urobiť (dôvod v stĺpci reason)
     rovnaký riadok - návrh pre jedno obdobie riadku sa prenesie na ostatné obdobia (propose_rows)
  3. NADBYTOČNÉ NÁVRHY: návrhy pre fakty, ktoré banka v v2 nezmenila (tie by opravu pokazili).

Výstupy v results/reports/corrections/:
  <pár>_corrections.csv  - každá zmena v1 -> v2 s návrhom a výsledkom
  <pár>_unneeded.csv     - návrhy pre fakty, ktoré banka nezmenila
  summary.csv            - počty výsledkov podľa typu zmeny
  methods.csv            - spoľahlivosť metód návrhu: precision = správne návrhy / všetky návrhy metódy

Spustenie:  .venv\\Scripts\\python -m reports.corrections
"""
import copy
import re
from collections import defaultdict
from pathlib import Path

import pandas as pd

from ocr.engines import ROOT
from reports.esef import ENTITY_CONCEPTS, NS, load_package, text_of
from reports.versions import fact_changes, pairs
from reports.xbrl_checks import (KEY, check_entity_tags, check_missing_members, esef_documents, load_facts,
                                 numeric_facts, prior_document)

OUT_DIR = ROOT / "results" / "reports" / "corrections"
VERSIONS_DIR = ROOT / "results" / "reports" / "versions"
HEADINGS = {f"{{{NS['xhtml']}}}h{i}" for i in range(1, 7)}


# ---------------------------------------------------------------- index inej správy

def canon(concept: str) -> str:
    """Prefix vlastnej taxonómie banky sa medzi rokmi mení vo veľkosti písmen (VÚB: VUB: / vub:)."""
    prefix, _, local = concept.partition(":")
    return f"{prefix.lower()}:{local}"


def report_index(facts: pd.DataFrame | None) -> dict | None:
    if facts is None:
        return None
    n = numeric_facts(facts)
    n["concept"] = n["concept"].map(canon)
    by_value = defaultdict(set)                       # (obdobie, dimenzie, |hodnota|) -> {(koncept, hodnota)}
    for r in n.itertuples():
        by_value[(r.period, r.dimensions, abs(r.value))].add((r.concept, r.value))
    return {"values": n.groupby(KEY)["value"].apply(set).to_dict(), "by_value": by_value,
            "periods": set(n["period"])}


def value_index(facts: pd.DataFrame) -> dict:
    n = facts[facts["numeric"] & facts["value"].notna()]
    return n.groupby(KEY)["value"].apply(set).to_dict()


# ---------------------------------------------------------------- návrhy opráv

def propose_numeric(key: tuple, v1_values: set, others: dict) -> dict:
    """Návrh opravy číselného faktu z iných správ banky (najprv nasledujúca, potom minuloročná)."""
    concept, period, dims = key
    key = (canon(concept), period, dims)
    reasons = []
    for label, o in others.items():
        if o is None:
            reasons.append(f"{label}: správa neexistuje")
            continue
        if period not in o["periods"]:
            reasons.append(f"{label}: obdobie v nej nie je")
            continue
        if key in o["values"]:
            vals = o["values"][key]
            if v1_values <= vals:
                reasons.append(f"{label}: rovnaká hodnota ako v1")
                continue
            if len(vals) == 1:
                return {"method": f"{label}_value", "proposed_concept": concept, "proposed_value": next(iter(vals))}
            reasons.append(f"{label}: viac rôznych hodnôt")
            continue
        candidates = {c for v in v1_values if v != 0
                      for c in o["by_value"].get((period, dims, abs(v)), set()) if c[0] != key[0]}
        if len({c[0] for c in candidates}) == 1:
            c, v = sorted(candidates)[0]
            return {"method": f"{label}_concept", "proposed_concept": c, "proposed_value": v}
        if v1_values and v1_values <= {0.0}:
            reasons.append(f"{label}: koncept tam nie je, hodnota 0 sa nedá spárovať")
        else:
            reasons.append(f"{label}: koncept tam nie je a hodnota nie je pod jediným iným konceptom")
    return {"method": "", "reason": "; ".join(reasons)}


def same_concept(a: str, b: str) -> str:
    """'same' - rovnaký koncept (VÚB mení prefix VUB: / vub: medzi rokmi),
    'same_name' - rovnaký názov v inej taxonómii (napr. ifrs-full: vs. vlastný koncept banky), inak ''."""
    pa, _, la = a.partition(":")
    pb, _, lb = b.partition(":")
    if la == lb and pa.lower() == pb.lower():
        return "same"
    return "same_name" if la.lower() == lb.lower() else ""


def judge_numeric(key: tuple, proposal: dict, v2: dict, v1: dict | None = None) -> str:
    if not proposal.get("method"):
        return "no_proposal"
    value = proposal["proposed_value"]
    target = canon(proposal["proposed_concept"])
    existing = {v for k, vals in (v1 or {}).items() if canon(k[0]) == target and k[1:] == key[1:] for v in vals}
    if target != canon(key[0]) and value in existing:
        # cieľový fakt už v v1 existuje: návrh v skutočnosti znamená "zmazať duplicitný tag"
        return "correct" if key not in v2 else "wrong"
    hits = {same_concept(proposal["proposed_concept"], k[0]) for k, vals in v2.items()
            if k[1:] == key[1:] and value in vals}
    if "same" in hits:
        return "correct"
    if "same_name" in hits:
        return "equivalent_concept"
    if value in v2.get(key, set()):
        return "value_only"
    return "wrong"


def propose_rows(proposals: dict, v1: dict) -> dict:
    """Rovnaký riadok výkazu v inom stĺpci (období): ak má riadok návrh pre jedno obdobie, rovnakú opravu
    navrhneme aj pre ostatné obdobia toho riadku (banka robí chybu znamienka či konceptu v celom riadku).
    Pomáha hlavne pri stĺpci "minulý rok", ktorý nasledujúca správa nepokrýva.
    Návrh odvodený z nasledujúcej správy má prednosť pred priamym návrhom z minuloročnej správy,
    lebo minuloročná správa často obsahuje tú istú chybu alebo vlastné chyby."""
    sources = defaultdict(list)                       # (koncept, dimenzie) -> [(kľúč, návrh)]
    for k, p in proposals.items():
        if p.get("method"):
            sources[(k[0], k[2])].append((k, p))
    for v in sources.values():
        v.sort(key=lambda kp: not kp[1]["method"].startswith("next_year"))
    out = dict(proposals)
    for k, vals in v1.items():
        own = proposals[k].get("method", "")
        if (own and not own.startswith("prior_year")) or len(vals) != 1 or 0 in vals:
            continue
        if own and not any(p["method"].startswith("next_year") for _, p in sources.get((k[0], k[2]), [])):
            continue
        value = next(iter(vals))
        for src, p in sources.get((k[0], k[2]), []):
            src_vals = v1[src]
            if src == k or len(src_vals) != 1 or (own and not p["method"].startswith("next_year")):
                continue
            src_value = next(iter(src_vals))
            if canon(p["proposed_concept"]) == canon(k[0]) and p["proposed_value"] == -src_value:
                out[k] = {"method": f"same_row_sign <- {p['method']}", "proposed_concept": k[0],
                          "proposed_value": -value}
                break
            if canon(p["proposed_concept"]) != canon(k[0]):
                sign = 1 if p["proposed_value"] == src_value else -1
                out[k] = {"method": f"same_row_concept <- {p['method']}", "proposed_concept": p["proposed_concept"],
                          "proposed_value": sign * value}
                break

    # výkaz zmien VI: riadok = (koncept, obdobie) naprieč stĺpcami (dimenziami); ak sa nenulové čísla riadku
    # presúvajú pod iný koncept, presunieme aj ostatné bunky riadku vrátane pomlčiek (0)
    targets = defaultdict(set)
    for k, p in out.items():
        if p.get("method") and k[2] and canon(p["proposed_concept"]) != canon(k[0]):
            targets[(k[0], k[1])].add((p["proposed_concept"], p["method"]))
    for k, vals in v1.items():
        t = targets.get((k[0], k[1]))
        if out[k].get("method") or not t or len({canon(c) for c, _ in t}) != 1 or len(vals) != 1:
            continue
        concept, method = sorted(t)[0]
        out[k] = {"method": f"same_row_concept <- {method.split(' <- ')[-1]}", "proposed_concept": concept,
                  "proposed_value": next(iter(vals))}
    return out


def propose_missing_zeros(v1: dict, others: dict) -> dict:
    """Pomlčky (0), ktoré iná správa banky má otagované a v1 nie: kľúč chýba v v1, ale v1 má ten koncept
    v tom istom období (s inými dimenziami), takže riadok vo výkaze je."""
    present = {(canon(k[0]), k[1]) for k in v1}
    v1_keys = {(canon(k[0]), k[1], k[2]) for k in v1}
    out = {}
    for label, o in others.items():
        if o is None:
            continue
        for key, vals in o["values"].items():
            if vals == {0.0} and key not in v1_keys and (key[0], key[1]) in present and key not in out:
                out[key] = {"method": f"{label}_zero", "proposed_concept": key[0], "proposed_value": 0.0}
    return out


def strip_headings(el, continuations: dict) -> str:
    """Text tagu (aj s pokračovaniami ix:continuation) bez nadpisov kapitol h1-h6.

    Nadpis môže byť v tagu (element h1-h6 vnútri) alebo môže celý fragment tagu ležať v nadpise
    (VÚB 2022: ix:continuation vnútri elementu nadpisu) - taký fragment vynecháme."""
    parts, node = [], el
    while node is not None:
        if any(a.tag in HEADINGS for a in node.iterancestors()):
            node = continuations.get(node.get("continuedAt"))
            continue
        clean = copy.deepcopy(node)
        for h in [x for x in clean.iter() if x.tag in HEADINGS]:
            h.getparent().remove(h)
        parts.append(text_of(clean))
        node = continuations.get(node.get("continuedAt"))
    # údaj je v texte často súčasťou vety ("Všeobecná úverová banka, a. s., so sídlom ...")
    return re.sub(r"\s+", " ", " ".join(parts)).strip().rstrip(",;:").strip()


def propose_entity_texts(pkg, facts: pd.DataFrame) -> dict:
    """Návrh textu pre tagy s údajmi o firme, ktoré check_entity_tags označila."""
    flagged = {i["concept"] for i in check_entity_tags(facts)}
    continuations = {c.get("id"): c for c in pkg.root.iter(f"{{{NS['ix']}}}continuation")}
    out = {}
    for el in pkg.root.iter(f"{{{NS['ix']}}}nonNumeric"):
        name = el.get("name")
        if name in flagged and name not in out:
            out[name] = strip_headings(el, continuations)
    return out


def document_language(pkg) -> str:
    return (pkg.root.get("{http://www.w3.org/XML/1998/namespace}lang") or pkg.root.get("lang") or "").lower()


# ---------------------------------------------------------------- jeden pár

def norm(text) -> str:
    return re.sub(r"\s+", " ", str(text)).strip()


def evaluate_pair(a: pd.Series, b: pd.Series, docs: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    p1, p2 = ROOT / a["organized_path"], ROOT / b["organized_path"]
    pkg1, pkg2 = load_package(p1), load_package(p2)
    f1, f2 = load_facts(p1), load_facts(p2)
    row = docs[docs["organized_path"] == a["organized_path"]].iloc[0]
    nxt, prv = prior_document(docs, row, +1), prior_document(docs, row)
    others = {"next_year": report_index(load_facts(nxt) if nxt else None),
              "prior_year": report_index(load_facts(prv) if prv else None)}

    changes = fact_changes(f1, f2)
    changes["dimensions"] = changes["dimensions"].fillna("")
    v1, v2 = value_index(f1), value_index(f2)
    row_labels = (pd.concat([f1, f2]).query("row_label != ''").drop_duplicates(KEY)
                  .set_index(KEY)["row_label"].to_dict())
    missing = {(i["concept"], i["period"], i["dimensions"]) for i in check_missing_members(f1)}
    entity_texts = propose_entity_texts(pkg1, f1)
    t2 = f2[~f2["numeric"]].drop_duplicates(KEY).set_index(KEY)["display_text"].map(norm).to_dict()

    proposals = propose_rows({k: propose_numeric(k, vals, others) for k, vals in v1.items()}, v1)
    zeros = propose_missing_zeros(v1, others)
    # cieľ presunu pod iný koncept: v v2 sa objaví ako "added" - je to druhá polovica tej istej opravy
    moved = {(canon(p["proposed_concept"]), k[1], k[2]): p | {"method": f"moved: {p['method']}"}
             for k, p in proposals.items() if p.get("method") and canon(p["proposed_concept"]) != canon(k[0])}

    rows = []
    for c in changes.itertuples():
        key = (c.concept, c.period, c.dimensions)
        r = {"change": c.change, "concept": c.concept, "row_label": row_labels.get(key, ""), "period": c.period,
             "dimensions": c.dimensions, "v1": c.v1, "v2": c.v2}
        if c.change in ("added", "added_zero"):
            ckey = (canon(c.concept), c.period, c.dimensions)
            if key in missing:
                p = {"method": "missing_member", "proposed_concept": c.concept, "proposed_value": 0.0}
            elif ckey in moved:
                p = moved[ckey]
            elif ckey in zeros:
                p = zeros[ckey]
            else:
                p = {"method": "", "reason": "riadok nemá chýbajúci stĺpec oproti väčšine riadkov "
                                             "a iná správa túto pomlčku nemá otagovanú"}
            r |= p | {"outcome": judge_numeric(key, p, v2)}
        elif c.change in ("sign_flip", "value_change", "concept_change", "removed"):
            p = proposals.get(key, {"method": "", "reason": ""})
            r |= p | {"outcome": judge_numeric(key, p, v2, v1)}
        elif c.change == "text_change" and c.concept in entity_texts:
            proposed = entity_texts[c.concept]
            r |= {"method": "strip_headings", "proposed_value": proposed,
                  "outcome": "correct" if norm(proposed) == t2.get(key) else "wrong"}
        else:
            r |= {"method": "", "outcome": "no_proposal",
                  "reason": "rozsah textového bloku: nemáme zdroj, z ktorého by sa dal odvodiť"
                  if c.change.startswith("text") else ""}
        rows.append(r)

    lang1, lang2 = document_language(pkg1), document_language(pkg2)
    if lang1[:2] != "sk":
        rows.append({"change": "language", "concept": "xml:lang", "v1": lang1, "v2": lang2, "method": "language",
                     "proposed_value": "sk", "outcome": "correct" if lang2[:2] == "sk" else "wrong"})
    out = pd.DataFrame(rows)

    # návrhy pre fakty, ktoré banka nezmenila: tie by opravu pokazili
    changed_keys = set(map(tuple, changes[KEY].values))
    unneeded = []
    for key, vals in v1.items():
        if key in changed_keys:
            continue
        p = proposals[key]
        if p.get("method"):
            unneeded.append({"concept": key[0], "row_label": row_labels.get(key, ""), "period": key[1],
                             "dimensions": key[2], "v1": sorted(vals), **p})
    for key in missing - changed_keys:
        unneeded.append({"concept": key[0], "period": key[1], "dimensions": key[2], "method": "missing_member",
                         "proposed_concept": key[0], "proposed_value": 0.0})
    added_keys = {(canon(k[0]), k[1], k[2]) for k in changed_keys}
    for key, p in zeros.items():
        if key not in added_keys:
            unneeded.append({"concept": key[0], "period": key[1], "dimensions": key[2], **p})
    return out, pd.DataFrame(unneeded)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    docs = esef_documents()
    summary, methods = [], []
    for a, b in pairs():
        if a["format"] == "pdf" or b["format"] == "pdf":
            continue
        name = f"{a['bank']}_{a['year']}_{Path(a['organized_path']).stem.split('_')[-1]}"
        out, unneeded = evaluate_pair(a, b, docs)
        found = pd.read_csv(VERSIONS_DIR / f"{name}_changes.csv", dtype=str).fillna("")
        out = out.merge(found[["change", "concept", "period", "dimensions", "found_by"]].drop_duplicates(),
                        on=["change", "concept", "period", "dimensions"], how="left")
        out.loc[out["change"] == "language", "found_by"] = "language"
        out.to_csv(OUT_DIR / f"{name}_corrections.csv", index=False, encoding="utf-8")
        unneeded.to_csv(OUT_DIR / f"{name}_unneeded.csv", index=False, encoding="utf-8")
        for change, g in out.groupby("change"):
            summary.append({"pair": name, "change": change, "total": len(g),
                            "detected": int((g["found_by"].fillna("") != "").sum()),
                            **g["outcome"].value_counts().to_dict()})
        summary.append({"pair": name, "change": "UNNEEDED_PROPOSALS", "total": len(unneeded),
                        **(unneeded["method"].value_counts().to_dict() if len(unneeded) else {})})
        print(name, out["outcome"].value_counts().to_dict(), "unneeded:", len(unneeded), flush=True)
        # spoľahlivosť metód: návrhy pre zmenené fakty (podľa výsledku) + nadbytočné návrhy
        used = set(out["method"].dropna()) | set(unneeded.get("method", pd.Series(dtype=str)))
        for method in sorted(used - {""}):
            g = out[out["method"] == method]
            row = {"pair": name, "method": method, **g["outcome"].value_counts().to_dict(),
                   "unneeded": int((unneeded["method"] == method).sum()) if len(unneeded) else 0}
            methods.append(row)
    s = pd.DataFrame(summary).fillna(0)
    s.to_csv(OUT_DIR / "summary.csv", index=False, encoding="utf-8")
    m = pd.DataFrame(methods).fillna(0)
    outcomes = [c for c in ("correct", "equivalent_concept", "value_only", "wrong", "unneeded") if c in m]
    m["proposals"] = m[outcomes].sum(axis=1)
    m["precision"] = (m.get("correct", 0) / m["proposals"]).round(3)
    m.to_csv(OUT_DIR / "methods.csv", index=False, encoding="utf-8")
    print(s.to_string())
    print(m.to_string())


if __name__ == "__main__":
    main()
