"""Úloha 4: jeden vstupný dokument -> rozpoznanie typu -> čítanie (tagy / text / OCR) -> overenie -> výstup.

  typ                     | ako čítame                         | ako overujeme
  ------------------------|------------------------------------|----------------------------------------------
  esef (ZIP/XBRI s iXBRL) | XBRL tagy (reports/esef.py)        | kontroly tagov (xbrl_checks), údaje o firme vs.
                          |                                    | GLEIF/RPO/RÚZ/VIES (entity_verify), obsah (document_checks)
  pdf_text (PDF s textom) | textová vrstva PDF (PyMuPDF)       | IČO -> RPO/GLEIF/RÚZ, názov a adresa z registra
                          |                                    | v texte, súvahová rovnica (pdf_figures), obsah
  pdf_scan (sken)         | OCR (Tesseract slk, 200 DPI)       | to isté ako pdf_text, ale z OCR textu
  other                   | -                                  | -

Typ sa určuje podľa obsahu, nie podľa prípony:
  * ZIP, ktorý (aj vnorene) obsahuje .xhtml s menným priestorom Inline XBRL -> esef
  * PDF: ak aspoň polovica strán nemá textovú vrstvu -> pdf_scan, inak pdf_text

Výstup: results/reports/pipeline/<dokument>.json a .xml (rovnaká štruktúra pre všetky typy):
  document (súbor, typ, metóda čítania) / entity (údaje o firme a ich zdroj) / figures (kľúčové čísla)
  / checks (všetky kontroly: názov, stav, správa)

Spustenie:
    .venv\\Scripts\\python -m reports.pipeline <súbor> [--year 2024] [--ico 00686930]
    .venv\\Scripts\\python -m reports.pipeline --all          (všetky dokumenty z manifestu)
"""
import argparse
import io
import json
import re
import unicodedata
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pandas as pd
import pymupdf

from ocr.engines import ROOT
from ocr.validation import is_valid_ico
from reports import apis
from reports.document_checks import MIN_CHARS, check_pages, report_year
from reports.entity_check import find_icos, normalize
from reports.packages import find_esef_package
from reports.pdf_figures import find_totals, join_words, page_lines

OUT_DIR = ROOT / "results" / "reports" / "pipeline"
OCR_DPI = 200            # z rozšíreného testu Tesseractu: najlepšia presná zhoda čísel (88,4 %)
OCR_WORKERS = 10


# ---------------------------------------------------------------- 1. rozpoznanie typu

def detect(path: Path) -> dict:
    data = path.read_bytes()
    if data[:4] == b"%PDF":
        with pymupdf.open(path) as doc:
            empty = sum(len(p.get_text().strip()) < MIN_CHARS for p in doc)
            pages = len(doc)
        kind = "pdf_scan" if pages and empty >= 0.5 * pages else "pdf_text"
        return {"kind": kind, "pages": pages, "pages_without_text": empty}
    if zipfile.is_zipfile(io.BytesIO(data)):
        found = find_esef_package(path)
        if found:
            package, chain = found
            with zipfile.ZipFile(io.BytesIO(package)) as z:
                xhtml = next(n for n in z.namelist() if n.lower().endswith(".xhtml"))
                ixbrl = b"http://www.xbrl.org/2013/inlineXBRL" in z.read(xhtml)[:200_000]
            return {"kind": "esef" if ixbrl else "xhtml", "container": chain or "zip"}
    return {"kind": "other"}


# ---------------------------------------------------------------- 2. čítanie

def _ocr_page(args) -> tuple[str, list[str]]:
    """OCR jednej strany: text a riadky (Tesseract vracia čísla blok/odsek/riadok pre každé slovo)."""
    path, index = args
    import pytesseract
    from ocr.engines import TESSERACT_CMD
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
    with pymupdf.open(path) as doc:
        pix = doc[index].get_pixmap(dpi=OCR_DPI)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
    d = pytesseract.image_to_data(img, lang="slk", output_type=pytesseract.Output.DICT,
                                  config=f"--tessdata-dir {(ROOT / 'tessdata' / 'best').as_posix()} --psm 3")
    lines = {}
    px_per_pt = OCR_DPI / 72          # súradnice Tesseractu sú v pixeloch, medzeru stĺpcov meriame v bodoch
    for i, word in enumerate(d["text"]):
        if str(word).strip():
            x0, x1 = d["left"][i] / px_per_pt, (d["left"][i] + d["width"][i]) / px_per_pt
            lines.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append((x0, x1, str(word)))
    text_lines = [join_words(ws) for ws in lines.values()]
    return "\n".join(l.replace(" | ", " ") for l in text_lines), text_lines


def read_pdf(path: Path, kind: str) -> tuple[list[str], list[list[str]]]:
    """Strany ako text a ako riadky; pri skene cez OCR (paralelne po stranách)."""
    if kind == "pdf_text":
        with pymupdf.open(path) as doc:
            return [p.get_text() for p in doc], [page_lines(p) for p in doc]
    # OCR je pomalé (~1 s na stranu) - výsledok si uložíme a pri ďalšom behu ho použijeme
    cache = OUT_DIR / "ocr_cache" / f"{path.stem}.json"
    if cache.exists():
        results = json.loads(cache.read_text(encoding="utf-8"))
    else:
        with pymupdf.open(path) as doc:
            n = len(doc)
        with ProcessPoolExecutor(OCR_WORKERS) as pool:
            results = list(pool.map(_ocr_page, [(path, i) for i in range(n)]))
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    return [r[0] for r in results], [r[1] for r in results]


# ---------------------------------------------------------------- 3. overenie

def check(name, status, message="", **extra) -> dict:
    return {"check": name, "status": status, "message": message, **extra}


def verify_pdf_entity(text: str, ico_hint: str | None) -> tuple[dict, list[dict]]:
    """PDF nemá tagy: IČO nájdeme v texte, zvyšok údajov vezmeme z registrov a overíme, či sú v texte."""
    entity, checks = {}, []
    icos = [i for i in find_icos(text) if is_valid_ico(i)]
    entity["icos_in_text"] = icos
    ico = ico_hint if ico_hint in icos else (icos[0] if icos else ico_hint)
    if not ico:
        return entity, [check("ico", "not_in_document", "IČO sa v texte nenašlo")]
    entity["ico"] = ico
    checks.append(check("ico_in_text", "ok" if ico in icos else "not_in_document", ico))
    checks.append(check("ico_checksum", "ok" if is_valid_ico(ico) else "mismatch", ico))

    norm = " " + normalize(text) + " "
    rpo = apis.rpo_entity(ico)
    if rpo is None:
        checks.append(check("ico_exists", "mismatch", "IČO nie je v RPO"))
        return entity, checks
    checks.append(check("ico_exists", "ok", "RPO"))
    name = rpo["fullNames"][-1]["value"].split(";")[0] if rpo.get("fullNames") else None
    entity["name"] = name
    if name:
        core = re.sub(r"\b(a s|as|s r o)\b", " ", normalize(name)).split()
        checks.append(check("name_in_text", "ok" if " ".join(core) in norm else "not_in_document", name))
    addr = next((a for a in rpo.get("addresses", []) if not a.get("validTo")), None)
    if addr:
        street = normalize(f"{addr.get('street', '')} {addr.get('buildingNumber', '')}")
        entity["registered_address"] = f"{addr.get('street', '')} {addr.get('buildingNumber', '')}, " \
                                       f"{' '.join(addr.get('postalCodes', []))} {addr.get('municipality', {}).get('value', '')}"
        checks.append(check("address_in_text", "ok" if street in norm else "not_in_document", entity["registered_address"]))
    # LEI podľa IČO (GLEIF registeredAs) - PDF ho nemá, ale register áno
    lei = apis.gleif_by_ico(ico)
    if lei:
        entity["lei"] = lei
        checks.append(check("lei_by_ico", "ok", lei, register="GLEIF"))
    return entity, checks


def process_pdf(path: Path, info: dict, year: int | None, ico: str | None) -> dict:
    pages, lines = read_pdf(path, info["kind"])
    text = unicodedata.normalize("NFKC", "\n".join(pages))
    entity, checks = verify_pdf_entity(text, ico)
    detected_year = report_year(pages)
    checks += [check(i["check"], "issue", i["message"]) for i in check_pages(pages, year, entity.get("ico"))]

    # súvahová rovnica: strana, kde aktíva spolu = záväzky a vlastné imanie spolu
    figures = []
    best = None
    for i, page_l in enumerate(lines):
        totals = find_totals(page_l)
        if "assets" in totals and "liab_equity" in totals:
            ok = totals["assets"][0] == totals["liab_equity"][0]
            if best is None or (ok and not best[2]):
                best = (i + 1, totals, ok)
            if ok:
                break
    if best:
        page, totals, ok = best
        figures.append({"name": "total_assets", "value": totals["assets"][0], "page": page, "source": info["kind"]})
        figures.append({"name": "total_liabilities_and_equity", "value": totals["liab_equity"][0], "page": page,
                        "source": info["kind"]})
        checks.append(check("balance_identity", "ok" if ok else "mismatch",
                            f"strana {page}: aktíva {totals['assets'][0]:,.0f}, pasíva {totals['liab_equity'][0]:,.0f}"))
        # aj stĺpec minulého obdobia: nesúlad tu býva chyba čítania (OCR), nie chyba v správe
        if len(totals["assets"]) > 1 and len(totals["liab_equity"]) > 1:
            a_prev, l_prev = totals["assets"][1], totals["liab_equity"][1]
            checks.append(check("balance_identity_prior", "ok" if a_prev == l_prev else "mismatch",
                                f"strana {page}: aktíva {a_prev:,.0f}, pasíva {l_prev:,.0f}"))
    else:
        checks.append(check("balance_identity", "not_in_document", "súvaha (aktíva spolu / pasíva spolu) nenájdená"))
    return {"entity": entity, "figures": figures, "checks": checks, "detected_year": detected_year}


KEY_CONCEPTS = {"ifrs-full:Assets": "total_assets", "ifrs-full:Liabilities": "total_liabilities",
                "ifrs-full:Equity": "total_equity", "ifrs-full:ProfitLoss": "profit_loss",
                "ifrs-full:EquityAndLiabilities": "total_liabilities_and_equity"}


def process_esef(path: Path, year: int | None, prior: Path | None = None, following: Path | None = None) -> dict:
    from reports.entity_verify import extract, verify
    from reports.xbrl_checks import run_checks

    data = extract(path)
    entity_checks, ico = verify(data)
    entity = {k: v for k, v in data.items() if k not in ("text",)} | {"ico": ico}
    checks = [check(f"{c['field']}@{c['register']}", c["status"], f"{c['document_value']} | {c['register_value']}")
              for c in entity_checks]
    issues = run_checks(path, prior, following)
    for r in issues.itertuples():
        checks.append(check(r.check, "issue", f"{r.concept} {r.period} {r.dimensions} {r.message}".strip()))
    checks += [check(i["check"], "issue", i["message"])
               for i in check_pages([data["text"]], year, ico, paginated=False)
               if i["check"] not in ("too_short",)]

    from reports.esef import load_package, parse_facts
    facts = parse_facts(load_package(path))
    facts = facts[facts["concept"].isin(KEY_CONCEPTS) & (facts["dimensions"].fillna("") == "") & facts["value"].notna()]
    end = data["period_end"]
    figures = [{"name": KEY_CONCEPTS[r.concept], "concept": r.concept, "period": r.period, "value": r.value,
                "source": "xbrl_tag"}
               for r in facts.drop_duplicates(["concept", "period"]).itertuples()
               if r.period == end or r.period.endswith(f"..{end}")]
    # súvahová rovnica aj z tagov
    vals = {f["name"]: f["value"] for f in figures}
    if "total_assets" in vals and {"total_liabilities", "total_equity"} <= vals.keys():
        ok = abs(vals["total_assets"] - vals["total_liabilities"] - vals["total_equity"]) < 1000
        checks.append(check("balance_identity", "ok" if ok else "mismatch", "aktíva = záväzky + vlastné imanie (tagy)"))
    return {"entity": entity, "figures": figures, "checks": checks, "detected_year": int(end[:4])}


def process(path: Path, year: int | None = None, ico: str | None = None,
            prior: Path | None = None, following: Path | None = None) -> dict:
    info = detect(path)
    result = {"document": {"file": path.name, **info,
                           "method": {"esef": "xbrl_tags", "pdf_text": "pdf_text_layer", "pdf_scan": "ocr_tesseract_slk"}
                           .get(info["kind"], "none"),
                           "expected_year": year}}
    if info["kind"] == "esef":
        result |= process_esef(path, year, prior, following)
    elif info["kind"] in ("pdf_text", "pdf_scan"):
        result |= process_pdf(path, info, year, ico)
    else:
        result |= {"entity": {}, "figures": [], "checks": [check("format", "unsupported", info["kind"])]}
    return result


# ---------------------------------------------------------------- 4. výstup

def to_xml(result: dict) -> ET.Element:
    root = ET.Element("document", {k: str(v) for k, v in result["document"].items() if v is not None})
    entity = ET.SubElement(root, "entity")
    for k, v in result["entity"].items():
        if v not in (None, "", []):
            ET.SubElement(entity, "field", name=k).text = " ".join(v) if isinstance(v, list) else str(v)
    figures = ET.SubElement(root, "figures")
    for f in result["figures"]:
        ET.SubElement(figures, "figure", {k: str(v) for k, v in f.items() if k != "value"}).text = f"{f['value']:.0f}"
    checks = ET.SubElement(root, "checks")
    for c in result["checks"]:
        ET.SubElement(checks, "check", {k: str(v) for k, v in c.items() if k != "message"}).text = c["message"]
    ET.indent(root)
    return root


def save(result: dict, stem: str):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"{stem}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    ET.ElementTree(to_xml(result)).write(OUT_DIR / f"{stem}.xml", encoding="utf-8", xml_declaration=True)


def run_all():
    from reports.download import MANIFEST
    from reports.xbrl_checks import esef_documents, prior_document
    m = pd.read_csv(MANIFEST, dtype=str)
    m = m[m["organized_path"].notna()]
    docs = esef_documents()
    rows = []
    for row in m.itertuples():
        path = ROOT / row.organized_path
        prior = following = None
        if row.format in ("esef", "esef_nested"):
            r = docs[docs["organized_path"] == row.organized_path].iloc[0]
            prior, following = prior_document(docs, r), prior_document(docs, r, +1)
        result = process(path, int(row.year), row.ico.zfill(8), prior, following)
        save(result, path.stem)
        counts = pd.Series([c["status"] for c in result["checks"]]).value_counts().to_dict()
        rows.append({"document": path.stem, "bank": row.bank, "year": row.year, "format": row.format,
                     "kind": result["document"]["kind"], "method": result["document"]["method"],
                     "ico": result["entity"].get("ico"), "detected_year": result.get("detected_year"),
                     **{f"n_{k}": v for k, v in counts.items()},
                     **{c["check"]: c["status"] for c in result["checks"]
                        if c["check"] in ("balance_identity", "ico_exists", "name_in_text", "address_in_text")}})
        print(f"{path.stem:55s} {result['document']['kind']:9s} {counts}", flush=True)
    pd.DataFrame(rows).to_csv(OUT_DIR / "summary.csv", index=False, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?")
    ap.add_argument("--year", type=int)
    ap.add_argument("--ico")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()
    if args.all:
        run_all()
        return
    path = Path(args.file)
    result = process(path, args.year, args.ico)
    save(result, path.stem)
    print(json.dumps({k: result[k] for k in ("document", "entity", "figures")}, ensure_ascii=False, indent=1, default=str))
    for c in result["checks"]:
        print(f"  [{c['status']:15s}] {c['check']:35s} {c['message'][:100]}")


if __name__ == "__main__":
    main()
