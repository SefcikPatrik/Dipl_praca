"""Čítanie výročnej správy cez tagy: parser ESEF balíka (XHTML s Inline XBRL).

ESEF balík je ZIP (.zip / .xbri) s:
  reports/*.xhtml              - samotná správa; údaje sú v nej označené tagmi ix:nonFraction (čísla)
                                 a ix:nonNumeric (texty), kontexty (obdobie, entita) sú v ix:resources
  www.../*_lab-sk.xml          - slovenské popisky vlastných (extension) konceptov banky
  META-INF/                    - popis balíka

Okrem samotných faktov zisťujeme aj štruktúru dokumentu:
  * je stránkovaný? (strany ako <div class="...page..."> alebo CSS page-break)
  * sú čísla v skutočných tabuľkách <table>, alebo sú tabuľky poskladané z umiestnených <div>?

Spustenie (súhrn pre všetky balíky v data/reports/esef_tagged/):
    .venv\\Scripts\\python -m reports.esef
"""
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from lxml import etree

from ocr.engines import ROOT

NS = {
    "ix": "http://www.xbrl.org/2013/inlineXBRL",
    "xbrli": "http://www.xbrl.org/2003/instance",
    "xbrldi": "http://xbrl.org/2006/xbrldi",
    "link": "http://www.xbrl.org/2003/linkbase",
    "xlink": "http://www.w3.org/1999/xlink",
    "xhtml": "http://www.w3.org/1999/xhtml",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
XHTML = "{%s}" % NS["xhtml"]

# IFRS koncepty so všeobecnými údajmi o účtovnej jednotke (zverejňujú sa povinne)
ENTITY_CONCEPTS = {
    "ifrs-full:NameOfReportingEntityOrOtherMeansOfIdentification": "name",
    "ifrs-full:AddressOfRegisteredOfficeOfEntity": "registered_address",
    "ifrs-full:DomicileOfEntity": "domicile",
    "ifrs-full:LegalFormOfEntity": "legal_form",
    "ifrs-full:CountryOfIncorporation": "country",
    "ifrs-full:PrincipalPlaceOfBusiness": "principal_place_of_business",
    "ifrs-full:NameOfParentEntity": "parent_name",
    "ifrs-full:NameOfUltimateParentOfGroup": "ultimate_parent_name",
}


@dataclass
class EsefPackage:
    path: Path
    xhtml_name: str
    root: etree._Element
    labels_sk: dict


def load_package(path: Path) -> EsefPackage:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        xhtml_name = next(n for n in names if n.lower().endswith(".xhtml") and "/reports/" in n.lower()
                          or n.lower().endswith(".xhtml"))
        parser = etree.XMLParser(huge_tree=True, recover=True)
        root = etree.fromstring(z.read(xhtml_name), parser)
        labels = {}
        for lab in [n for n in names if n.lower().endswith("_lab-sk.xml")]:
            labels.update(_read_labels(z.read(lab)))
    return EsefPackage(path, xhtml_name, root, labels)


def _read_labels(data: bytes) -> dict:
    """Popisky z linkbase: locator (href na koncept) -> label (text)."""
    root = etree.fromstring(data)
    loc = {l.get(f"{{{NS['xlink']}}}label"): l.get(f"{{{NS['xlink']}}}href").split("#")[-1]
           for l in root.iter(f"{{{NS['link']}}}loc")}
    texts = {}
    for lab in root.iter(f"{{{NS['link']}}}label"):
        if lab.get(f"{{{NS['xlink']}}}role", "").endswith("/label"):
            texts[lab.get(f"{{{NS['xlink']}}}label")] = (lab.text or "").strip()
    labels = {}
    for arc in root.iter(f"{{{NS['link']}}}labelArc"):
        concept = loc.get(arc.get(f"{{{NS['xlink']}}}from"))
        text = texts.get(arc.get(f"{{{NS['xlink']}}}to"))
        if concept and text:
            # href fragment býva v tvare "prefix_Concept"; prevedieme na "prefix:Concept"
            labels[concept.replace("_", ":", 1)] = text
    return labels


def text_of(el) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def parse_number(text: str, fmt: str | None) -> float | None:
    """Prevod zobrazeného čísla na hodnotu podľa ixt formátu (num-comma-decimal, num-dot-decimal, fixed-zero...)."""
    fmt = (fmt or "").split(":")[-1]
    if "zero" in fmt:
        return 0.0
    t = re.sub(r"[\s  ]", "", text)
    if not t or t in {"-", "–", "—"}:
        return 0.0
    if "comma-decimal" in fmt or "numcommadecimal" in fmt:
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    t = re.sub(r"[^\d.\-]", "", t)
    try:
        return float(t)
    except ValueError:
        return None


def parse_contexts(root) -> dict:
    contexts = {}
    for ctx in root.iter(f"{{{NS['xbrli']}}}context"):
        period = ctx.find("xbrli:period", NS)
        instant = period.findtext("xbrli:instant", namespaces=NS)
        start = period.findtext("xbrli:startDate", namespaces=NS)
        end = period.findtext("xbrli:endDate", namespaces=NS)
        dims = {m.get("dimension"): (m.text or "").strip() for m in ctx.iter(f"{{{NS['xbrldi']}}}explicitMember")}
        contexts[ctx.get("id")] = {
            "lei": ctx.findtext("xbrli:entity/xbrli:identifier", namespaces=NS),
            "period": instant or f"{start}..{end}",
            "dimensions": ";".join(f"{k}={v}" for k, v in sorted(dims.items())),
        }
    return contexts


def page_containers(root) -> tuple[list, str]:
    """Nájde elementy, ktoré predstavujú strany dokumentu, a vráti aj spôsob, ako sme ich našli."""
    by_class = [el for el in root.iter(f"{XHTML}div")
                if any(re.fullmatch(r"(aw)?page|pf|page\d*|pagebreak", c) for c in (el.get("class") or "").split())]
    if by_class:
        return by_class, "div.page class"
    breaks = [el for el in root.iter() if isinstance(el.tag, str)
              and re.search(r"(page-break-(before|after)|break-(before|after))\s*:\s*(always|page)", el.get("style") or "")]
    if len(breaks) > 1:
        return breaks, "CSS page-break"
    # prevodníky z PDF do HTML robia strany ako <div> s pevnou šírkou a výškou (napr. width:893px;height:1263px),
    # vnútri ktorých je text absolútne umiestnený
    fixed = [el for el in root.iter(f"{XHTML}div") if _is_fixed_size_page(el.get("style") or "")]
    fixed = [el for el in fixed if not any(_is_fixed_size_page(a.get("style") or "") for a in el.iterancestors())]
    if len(fixed) > 1:
        return fixed, "fixed-size div"
    return [], "none"


def _is_fixed_size_page(style: str) -> bool:
    size = lambda prop: re.search(rf"(?<![-\w]){prop}\s*:\s*(\d+(\.\d+)?)(px|pt|mm|cm|in)", style)
    w, h = size("width"), size("height")
    if not (w and h):
        return False
    # orientačne: strana je vyššia než ~400 px a pomer strán zodpovedá A4 na výšku alebo na šírku
    wv, hv = float(w.group(1)), float(h.group(1))
    return hv > 400 and 0.5 < wv / hv < 1.6


def parse_facts(pkg: EsefPackage) -> pd.DataFrame:
    root = pkg.root
    contexts = parse_contexts(root)
    continuations = {c.get("id"): c for c in root.iter(f"{{{NS['ix']}}}continuation")}

    # index strany a tabuľky pre každý element (cez predkov)
    pages, _ = page_containers(root)
    page_of = {id(p): i + 1 for i, p in enumerate(pages)}
    tables = list(root.iter(f"{XHTML}table"))
    table_of = {id(t): i + 1 for i, t in enumerate(tables)}

    rows = []
    for el in root.iter(f"{{{NS['ix']}}}nonFraction", f"{{{NS['ix']}}}nonNumeric"):
        numeric = el.tag.endswith("nonFraction")
        name = el.get("name")
        ctx = contexts.get(el.get("contextRef"), {})
        display = text_of(el)

        if not numeric:
            # dlhé texty pokračujú v ix:continuation (continuedAt -> id -> continuedAt ...)
            parts, nxt = [display], el.get("continuedAt")
            while nxt and nxt in continuations:
                parts.append(text_of(continuations[nxt]))
                nxt = continuations[nxt].get("continuedAt")
            display = " ".join(parts)

        page_no = table_no = None
        row_label = ""
        for anc in el.iterancestors():
            if table_no is None and id(anc) in table_of:
                table_no = table_of[id(anc)]
            if anc.tag == f"{XHTML}tr" and not row_label:
                cells = [text_of(td) for td in anc if isinstance(td.tag, str)]
                row_label = next((c for c in cells if c and not re.fullmatch(r"[\d\s.,()\-–]+", c)), "")
            if id(anc) in page_of:
                page_no = page_of[id(anc)]
                break

        value = None
        if numeric:
            value = parse_number(display, el.get("format"))
            if value is not None:
                value *= 10 ** int(el.get("scale") or 0)
                if el.get("sign") == "-":
                    value = -value

        rows.append({
            "fact_id": el.get("id"),
            "concept": name,
            "label_sk": pkg.labels_sk.get(name, ""),
            "numeric": numeric,
            "display_text": display if numeric else display[:500],
            "value": value,
            "unit": el.get("unitRef"),
            "scale": el.get("scale"),
            "decimals": el.get("decimals"),
            "sign": el.get("sign"),
            "format": el.get("format"),
            "nil": el.get(f"{{{NS['xsi']}}}nil") == "true",
            "period": ctx.get("period"),
            "dimensions": ctx.get("dimensions"),
            "lei": ctx.get("lei"),
            "page": page_no,
            "table": table_no,
            "row_label": row_label[:120],
        })
    return pd.DataFrame(rows)


def document_structure(pkg: EsefPackage, facts: pd.DataFrame) -> dict:
    pages, method = page_containers(pkg.root)
    numeric = facts[facts["numeric"]]
    return {
        "xhtml_mb": round(len(etree.tostring(pkg.root)) / 1e6, 1),
        "paginated": bool(pages),
        "pagination_method": method,
        "pages": len(pages),
        "html_tables": sum(1 for _ in pkg.root.iter(f"{XHTML}table")),
        "images": sum(1 for _ in pkg.root.iter(f"{XHTML}img")),
        "facts": len(facts),
        "numeric_facts": len(numeric),
        "text_facts": int((~facts["numeric"]).sum()),
        "numeric_in_html_table_pct": round(100 * numeric["table"].notna().mean(), 1) if len(numeric) else 0.0,
        "concepts": facts["concept"].nunique(),
        "extension_concepts": int((~facts["concept"].str.startswith("ifrs-full:")).sum()),
    }


def entity_facts(facts: pd.DataFrame) -> dict:
    """Všeobecné údaje o spoločnosti z tagov (prvý výskyt každého konceptu)."""
    out = {}
    for concept, key in ENTITY_CONCEPTS.items():
        hit = facts[facts["concept"] == concept]
        if len(hit):
            out[key] = hit.iloc[0]["display_text"]
    lei = facts["lei"].dropna()
    out["lei"] = lei.iloc[0] if len(lei) else None
    return out


def main():
    from reports.download import DATA_DIR, MANIFEST
    out_dir = ROOT / "results" / "reports" / "facts"
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = pd.read_csv(MANIFEST, dtype=str)
    esef = manifest[manifest["format"].isin(["esef", "esef_nested"])]
    rows = []
    for item in esef.itertuples():
        path = ROOT / item.organized_path
        pkg = load_package(path)
        facts = parse_facts(pkg)
        facts.to_csv(out_dir / f"{path.stem}.csv", index=False, encoding="utf-8")
        info = {"bank": item.bank, "year": item.year, "file": path.name,
                **document_structure(pkg, facts), **{f"tag_{k}": v for k, v in entity_facts(facts).items()}}
        rows.append(info)
        print(f"{item.bank:9s} {item.year} faktov={info['facts']:5d} strán={info['pages']:4d} "
              f"({info['pagination_method']}) tabuliek={info['html_tables']:4d} "
              f"čísla v <table>={info['numeric_in_html_table_pct']:5.1f} %", flush=True)

    summary = pd.DataFrame(rows).sort_values(["bank", "year"])
    summary.to_csv(ROOT / "results" / "reports" / "esef_summary.csv", index=False, encoding="utf-8")
    print(f"\nUložené: results/reports/esef_summary.csv, fakty po dokumentoch v {out_dir.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
