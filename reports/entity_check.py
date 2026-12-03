"""Krok 4: vyhľadanie a overenie všeobecných údajov o spoločnosti (IČO, názov, adresa).

Pre každý dokument:
  1. nájdeme údaje:
       * ESEF: názov, adresa sídla a LEI z XBRL tagov; IČO z textu (IČO nie je IFRS tag)
       * PDF:  IČO z textovej vrstvy PDF (regex)
  2. IČO overíme kontrolným súčtom (mod 11)
  3. údaje porovnáme s dvoma verejnými registrami:
       * Register účtovných závierok (RÚZ) - podľa IČO: existuje firma? sedí názov a adresa?
       * GLEIF (globálny register LEI)      - podľa LEI: oficiálny názov, adresa, registračné číslo (= IČO)

Spustenie:  .venv\\Scripts\\python -m reports.entity_check
"""
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import pandas as pd
import pymupdf
import requests
from rapidfuzz import fuzz

from ocr.engines import ROOT
from ocr.validation import is_valid_ico
from reports import ruz_api
from reports.download import MANIFEST
from reports.esef import entity_facts, load_package, text_of

FACTS_DIR = ROOT / "results" / "reports" / "facts"
OUTPUT = ROOT / "results" / "reports" / "entity_checks.csv"

# IČO sa v správach píše rôzne, napr.:
#   "IČO: 00151653", "IČO: / Company ID: 36 854 140",
#   "identifikačné číslo (IČO) je 313 20 155", "Identifikačné číslo banky je 00 686 930"
# Za popisom preto povolíme krátky text bez číslic a číslice môžu byť oddelené medzerami.
ICO_RE = re.compile(
    r"(?:\bI\s?Č\s?O\b|\bIČ\b(?!\s*DPH)|identifikačné\s+číslo|company\s+id|corporate\s+id)"
    r"[^\d\n]{0,40}?"
    r"(\d(?:[\s ]{0,2}\d){5,7})(?![\s ]{0,2}\d)",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    """Na porovnanie: malé písmená, bez diakritiky a interpunkcie, zjednotené skratky."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\bc\.\s*", " ", text)            # "Hodžovo námestie č. 3" -> "... 3"
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def similarity(a: str, b: str) -> float:
    """Zhoda dvoch textov 0-100 bez ohľadu na poradie slov (token_set_ratio)."""
    if not a or not b:
        return float("nan")
    return fuzz.token_set_ratio(normalize(a), normalize(b))


def find_icos(text: str) -> list[str]:
    # NFKC rozloží typografické ligatúry ("Identiﬁkačné" s jedným znakom "ﬁ" -> "Identifikačné")
    text = unicodedata.normalize("NFKC", text)
    found = []
    for m in ICO_RE.finditer(text):
        ico = re.sub(r"\D", "", m.group(1)).zfill(8)
        if ico not in found:
            found.append(ico)
    return found


@lru_cache(maxsize=None)
def ruz_lookup(ico: str) -> dict:
    unit = ruz_api.unit_by_ico(ico)
    if not unit:
        return {"ruz_exists": False}
    address = f"{unit.get('ulica', '')}, {unit.get('psc', '')} {unit.get('mesto', '')}"
    return {"ruz_exists": unit.get("stav") != "ZMAZANÉ", "ruz_name": unit.get("nazovUJ"), "ruz_address": address}


@lru_cache(maxsize=None)
def gleif_lookup(lei: str) -> dict:
    r = requests.get(f"https://api.gleif.org/api/v1/lei-records/{lei}", timeout=30)
    if r.status_code != 200:
        return {"gleif_found": False}
    attr = r.json()["data"]["attributes"]
    entity = attr["entity"]
    addr = entity["legalAddress"]
    return {
        "gleif_found": True,
        "gleif_name": entity["legalName"]["name"],
        "gleif_address": f"{' '.join(addr['addressLines'])}, {addr.get('postalCode', '')} {addr.get('city', '')}",
        "gleif_registered_as": entity.get("registeredAs"),
        "gleif_status": f"{entity['status']}/{attr['registration']['status']}",
    }


def document_text_and_tags(row) -> tuple[str, dict]:
    path = ROOT / row.organized_path
    if row.format in ("esef", "esef_nested"):
        pkg = load_package(path)
        facts = pd.read_csv(FACTS_DIR / f"{path.stem}.csv", dtype={"lei": str})
        return text_of(pkg.root), entity_facts(facts)
    if row.format == "pdf":
        with pymupdf.open(path) as doc:
            return "\n".join(page.get_text() for page in doc), {}
    return "", {}


def check_document(row) -> dict:
    text, tags = document_text_and_tags(row)
    icos = find_icos(text)
    valid = [i for i in icos if is_valid_ico(i)]
    expected = row.ico.zfill(8)

    result = {
        "bank": row.bank, "year": row.year, "report_type": row.report_type, "format": row.format,
        "file": Path(row.organized_path).name, "text_chars": len(text),
        "icos_found": " ".join(icos), "icos_valid": " ".join(valid),
        "icos_invalid": " ".join(i for i in icos if i not in valid),
        "expected_ico_found": expected in valid,
        "tag_name": tags.get("name"), "tag_address": tags.get("registered_address"), "lei": tags.get("lei"),
    }

    # všetky platné IČO (aj dcérske spoločnosti) overíme v RÚZ: existuje taká firma?
    existing = [i for i in valid if ruz_lookup(i).get("ruz_exists")]
    result["icos_existing_in_ruz"] = " ".join(existing)
    result["icos_unknown_in_ruz"] = " ".join(i for i in valid if i not in existing)

    # IČO overíme v RÚZ (očakávané IČO banky; ak ho dokument obsahuje, porovnáme aj údaje z tagov)
    ruz = ruz_lookup(expected)
    result.update(ruz)
    result["name_vs_ruz"] = similarity(tags.get("name"), ruz.get("ruz_name"))
    result["address_vs_ruz"] = similarity(tags.get("registered_address"), ruz.get("ruz_address"))

    if tags.get("lei"):
        gleif = gleif_lookup(tags["lei"])
        result.update(gleif)
        result["gleif_ico_matches"] = gleif.get("gleif_registered_as") == expected
        result["name_vs_gleif"] = similarity(tags.get("name"), gleif.get("gleif_name"))
        result["address_vs_gleif"] = similarity(tags.get("registered_address"), gleif.get("gleif_address"))
    return result


def main():
    manifest = pd.read_csv(MANIFEST, dtype=str)
    manifest = manifest[manifest["organized_path"].notna() & manifest["format"].isin(["pdf", "esef", "esef_nested"])]
    rows = []
    for row in manifest.itertuples():
        try:
            r = check_document(row)
        except Exception as e:      # jeden pokazený súbor nesmie zastaviť celý beh
            r = {"bank": row.bank, "year": row.year, "file": Path(row.organized_path).name, "error": repr(e)}
        rows.append(r)
        print(f"{r['bank']:9s} {r['year']} {r.get('format', ''):11s} IČO nájdené={r.get('icos_valid', '')!s:22s} "
              f"očakávané={'áno' if r.get('expected_ico_found') else 'nie'} "
              f"názov~RÚZ={r.get('name_vs_ruz', float('nan')):5.0f} adresa~RÚZ={r.get('address_vs_ruz', float('nan')):5.0f}",
              flush=True)

    df = pd.DataFrame(rows)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT, index=False, encoding="utf-8")

    print("\n=== Súhrn ===")
    print(df.groupby("format").agg(
        dokumenty=("file", "count"),
        text_prázdny=("text_chars", lambda s: int((s == 0).sum())),
        ico_banky_nájdené=("expected_ico_found", "mean"),
    ).round(2).to_string())
    valid = df["icos_valid"].fillna("").str.split().explode().dropna()
    invalid = df["icos_invalid"].fillna("").str.split().explode().dropna()
    existing = df["icos_existing_in_ruz"].fillna("").str.split().explode().dropna()
    print(f"\nVšetky nájdené IČO (výskyty v dokumentoch): platný kontrolný súčet {len(valid)}, "
          f"neplatný {len(invalid)}; z platných existuje v RÚZ {len(existing)}")
    esef = df[df["format"].isin(["esef", "esef_nested"])]
    if len(esef):
        print("\nESEF: zhoda údajov z tagov s registrami (0-100, priemer):")
        print(esef[["name_vs_ruz", "address_vs_ruz", "name_vs_gleif", "address_vs_gleif"]].mean().round(1).to_string())
        print("GLEIF registeredAs = IČO banky:", esef["gleif_ico_matches"].mean().round(2))


if __name__ == "__main__":
    main()
