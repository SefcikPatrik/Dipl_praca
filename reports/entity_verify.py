"""Úloha 3: všetky údaje o spoločnosti z XBRL (ESEF) a ich overenie cez verejné registre.

Z dokumentu získame:
  * z tagov (povinné ESEF údaje): názov, adresa sídla, právna forma, sídlo (krajina), krajina registrácie,
    materská a hlavná materská spoločnosť, LEI (identifikátor v kontextoch), koniec obdobia,
    základné imanie (ifrs-full:IssuedCapital, prípadne stĺpec "základné imanie" vo výkaze zmien VI)
  * z textu (nie sú tagované): IČO, IČ DPH, zápis v obchodnom registri (oddiel/vložka)

Každý údaj porovnáme so všetkými registrami, ktoré ho majú (pozri reports/apis.py):

  údaj                    | GLEIF                  | RPO                          | RÚZ        | VIES
  ------------------------|------------------------|------------------------------|------------|------
  LEI                     | existuje, stav         |                              |            |
  názov                   | legalName (+ iné mená) | fullNames (k dátumu)         | nazovUJ    |
  adresa                  | legalAddress           | addresses (k dátumu)         | ulica, psc |
  právna forma            | ELF kód -> názov       | legalForms (k dátumu)        |            |
  krajina                 | jurisdiction           |                              |            |
  IČO                     | registeredAs           | existuje                     | existuje   |
  materská spoločnosť     | direct-parent (k dátumu)|                             |            |
  hlavná materská         | ultimate-parent (k dát.)|                             |            |
  základné imanie         |                        | equities (k dátumu)          |            |
  obchodný register       |                        | registrationNumbers          |            |
  štatutárny orgán        |                        | statutoryBodies (k dátumu)   |            |
  IČ DPH                  |                        |                              |            | valid
  ESEF podanie            | filings.xbrl.org: existuje (SHA-256), výsledok validátora Arelle |

"K dátumu" = údaj platný ku koncu účtovného obdobia správy (RPO má históriu, GLEIF pri vzťahoch
uvádza začiatok vzťahu). Ak register pozná len stav po konci obdobia, nález je register_changed_later.

Stav porovnania:
  ok                    - údaj v dokumente sa zhoduje s registrom (zhoda >= MATCH)
  mismatch              - nezhoduje sa
  definition_differs    - nezhoduje sa, ale register údaj definuje inak (GLEIF "direct parent" je najbližšia
                          materská spoločnosť, ktorá zostavuje konsolidovanú závierku, nie priamy vlastník)
  register_changed_later- register má údaj až od dátumu po konci obdobia
  not_in_document / not_in_register

Spustenie:  .venv\\Scripts\\python -m reports.entity_verify
"""
import hashlib
import re
import unicodedata

import pandas as pd
from rapidfuzz import fuzz

from ocr.engines import ROOT
from ocr.validation import is_valid_ico
from reports import apis, ruz_api
from reports.entity_check import find_icos, normalize, similarity
from reports.esef import entity_facts, load_package, parse_facts, text_of
from reports.xbrl_checks import esef_documents, lei_checksum_ok

OUT_DIR = ROOT / "results" / "reports" / "entity_verify"
MATCH = 85          # zhoda 0-100, od ktorej údaj považujeme za rovnaký

VAT_RE = re.compile(r"\bIČ\s?DPH\b[^\dA-Z\n]{0,20}(SK\s?\d{10})", re.IGNORECASE)
# "oddiel: Sa, vložka č. 71/B", "odd. Sa, vl. č. 341/B", "oddiel Sa, vložka číslo 501/B"
COURT_RE = re.compile(r"\bodd(?:iel|\.)\s*:?\s*(Sa|Po|Dr|Sro)\b[^\d\n]{0,30}?\bvl(?:ožk[ae]|\.)\s*(?:č\.|číslo)?\s*:?\s*"
                      r"(\d+\s*/\s*[A-Z])", re.IGNORECASE)

# krajiny v tagoch sú po slovensky a často v páde ("v Slovenskej republike")
COUNTRIES = {"slovensk": "SK", "rakusk": "AT", "talian": "IT", "belgick": "BE", "madar": "HU",
             "cesk": "CZ", "nemeck": "DE", "luxembur": "LU", "holand": "NL", "slovakia": "SK", "austria": "AT",
             "italy": "IT", "belgium": "BE", "hungary": "HU"}
LEGAL_FORMS = {"a s": "akciova spolocnost", "s r o": "spolocnost s rucenim obmedzenym",
               "as": "akciova spolocnost", "sro": "spolocnost s rucenim obmedzenym"}
# právne formy, ktoré pri porovnaní názvov firiem vynecháme ("Intesa Sanpaolo S.p.A." ~ "INTESA SANPAOLO SPA")
FORM_TOKENS = r"\b(a s|as|s p a|spa|ag|gmbh|nv|n v|sa|s a|se|plc|ltd|zrt)\b"


def country_code(text: str | None) -> str | None:
    t = normalize(text or "")
    return next((code for stem, code in COUNTRIES.items() if stem in t), None)


def strip_location(name: str | None) -> str:
    """'Raiffeisen CEE Region Holding GmbH, Viedeň, Rakúsko' -> 'Raiffeisen CEE Region Holding GmbH'."""
    if not name:
        return ""
    m = re.match(r"(.*?\b(?:a\.\s?s\.|s\.\s?p\.\s?a\.|spa|ag|gmbh|n\.\s?v\.|s\.\s?a\.|plc|ltd|se|nv|zrt\.?))(?:,|\s|$)",
                 name.strip(), re.IGNORECASE)
    return (m.group(1) if m else name.split(",")[0]).strip()


def company_score(doc: str | None, names: list[str]) -> float | None:
    """Zhoda názvu firmy s ktorýmkoľvek názvom z registra (bez právnej formy, poradie slov nerozhoduje).

    Prísnejšie ako token_set_ratio: "Intesa Sanpaolo" vs "Intesa Sanpaolo Holding International" nie je zhoda."""
    if not doc or not names:
        return None
    a = re.sub(FORM_TOKENS, " ", normalize(doc)).split()
    return max(fuzz.token_sort_ratio(" ".join(a), " ".join(re.sub(FORM_TOKENS, " ", normalize(n)).split()))
               for n in names)


def legal_form_score(doc: str | None, names: list[str]) -> float | None:
    if not doc or not names:
        return None
    d = normalize(doc)
    d = LEGAL_FORMS.get(d, d)
    return max(fuzz.ratio(d, normalize(n)) for n in names)


def address_score(doc: str | None, reg: str | None) -> float | None:
    """Adresa: rozhoduje ulica s číslom a PSČ; názov mesta býva zapísaný rôzne
    ("Bratislava 25" vs "Bratislava - mestská časť Staré Mesto")."""
    if not doc or not reg:
        return None
    psc = lambda s: re.sub(r"\s", "", (re.search(r"\b(\d{3}\s?\d{2})\b", s) or [""])[0])
    street = lambda s: normalize(re.split(r",", s)[0])
    s = fuzz.token_set_ratio(street(doc), street(reg))
    p_doc, p_reg = psc(doc), psc(reg)
    if p_doc and p_reg and p_doc != p_reg:
        return min(s, 50)
    return s


def rpo_address(a: dict) -> str:
    street = f"{a.get('street', '')} {a.get('buildingNumber', '')}".strip()
    return f"{street}, {' '.join(a.get('postalCodes', []))} {a.get('municipality', {}).get('value', '')}"


def gleif_address(addr: dict) -> str:
    return f"{' '.join(addr['addressLines'])}, {addr.get('postalCode', '')} {addr.get('city', '')}"


def gleif_names(entity: dict) -> list[str]:
    return ([entity["legalName"]["name"]] + [n["name"] for n in entity.get("otherNames", [])]
            + [n["name"] for n in entity.get("transliteratedOtherNames", [])])


def compare(field, register, doc_value, reg_value, score=None, status=None) -> dict:
    if status is None:
        if doc_value in (None, "", []):
            status = "not_in_document"
        elif reg_value in (None, "", []):
            status = "not_in_register"
        else:
            if score is None:
                score = similarity(str(doc_value), str(reg_value))
            status = "ok" if score >= MATCH else "mismatch"
    return {"field": field, "register": register, "document_value": doc_value, "register_value": reg_value,
            "score": score, "status": status}


# ---------------------------------------------------------------- extrakcia z dokumentu

def issued_capital(facts: pd.DataFrame, end: str) -> tuple[float | None, str | None]:
    """Základné imanie ku koncu obdobia: tag IssuedCapital, inak stĺpec IssuedCapitalMember vo výkaze zmien VI."""
    at_end = facts[(facts["period"] == end) & facts["value"].notna()]
    for concept, dims in (("ifrs-full:IssuedCapital", ""),
                          ("ifrs-full:Equity", "ifrs-full:ComponentsOfEquityAxis=ifrs-full:IssuedCapitalMember")):
        hit = at_end[(at_end["concept"] == concept) & (at_end["dimensions"] == dims)]
        if len(hit):
            return float(hit["value"].iloc[0]), hit["decimals"].iloc[0]
    return None, None


def extract(path) -> dict:
    """Všetky údaje o spoločnosti z jedného ESEF balíka (tagy + text)."""
    pkg = load_package(path)
    facts = parse_facts(pkg)
    facts["dimensions"] = facts["dimensions"].fillna("")
    text = unicodedata.normalize("NFKC", text_of(pkg.root))

    data = entity_facts(facts)
    data["period_end"] = facts["period"].dropna().map(lambda p: p.split("..")[-1]).max()
    data["issued_capital"], data["issued_capital_decimals"] = issued_capital(facts, data["period_end"])
    data["icos"] = [i for i in find_icos(text) if is_valid_ico(i)]
    data["vat"] = sorted({re.sub(r"\s", "", m.group(1)).upper() for m in VAT_RE.finditer(text)})
    data["court_registrations"] = sorted({f"{m.group(1).capitalize()}/{re.sub(r'\s', '', m.group(2)).upper()}"
                                          for m in COURT_RE.finditer(text)})
    data["text"] = text
    return data


# ---------------------------------------------------------------- overenie

def local_date(timestamp: str) -> str:
    """GLEIF dátumy sú v UTC: '2025-12-31T23:00:00Z' je 1. 1. 2026 v strednej Európe."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/Bratislava")).date().isoformat()


def gleif_parent_check(lei: str, kind: str, doc_name: str | None, end: str) -> dict:
    field = "parent_name" if kind == "direct" else "ultimate_parent_name"
    parent = apis.gleif_parent(lei, kind)
    if not parent:
        return compare(field, "GLEIF", doc_name, None)
    names = gleif_names(parent["data"]["attributes"]["entity"])
    score = company_score(doc_name, names)
    row = compare(field, "GLEIF", doc_name, names[0], score=score)
    if row["status"] == "mismatch":
        rel = apis.gleif_relationship(lei, kind)
        start = next((local_date(p["startDate"]) for p in rel["periods"] if p["type"] == "RELATIONSHIP_PERIOD"),
                     None) if rel else None
        if start and start > end:
            row["status"] = "register_changed_later"
            row["register_value"] += f" (od {start})"
        elif kind == "direct":
            row["status"] = "definition_differs"
    return row


def verify(data: dict) -> tuple[list[dict], str | None]:
    rows = []
    lei, end = data.get("lei"), data["period_end"]

    # --- LEI / GLEIF
    rows.append(compare("lei_checksum", "ISO 17442", lei, "mod 97 = 1", score=100 if lei_checksum_ok(lei) else 0))
    record = apis.gleif_record(lei) if lei else None
    g = record["data"]["attributes"] if record else None
    rows.append(compare("lei_exists", "GLEIF", lei, g["registration"]["status"] if g else None,
                        score=100 if g and g["registration"]["status"] in ("ISSUED", "PENDING_TRANSFER") else 0))
    ico = None
    if g:
        e = g["entity"]
        ico = (e.get("registeredAs") or "").zfill(8) or None
        rows.append(compare("name", "GLEIF", data.get("name"), e["legalName"]["name"],
                            score=company_score(data.get("name"), gleif_names(e))))
        reg_addr = gleif_address(e["legalAddress"])
        rows.append(compare("address", "GLEIF", data.get("registered_address"), reg_addr,
                            score=address_score(data.get("registered_address"), reg_addr)))
        elf = apis.gleif_legal_form(e["legalForm"]["id"]) if e["legalForm"].get("id") else None
        elf_names = [n["localName"] for n in elf["data"]["attributes"]["names"]] if elf else []
        rows.append(compare("legal_form", "GLEIF", data.get("legal_form"), " / ".join(elf_names) or None,
                            score=legal_form_score(data.get("legal_form"), elf_names)))
        doc_country = country_code(data.get("country") or data.get("domicile"))
        rows.append(compare("country", "GLEIF", doc_country, e.get("jurisdiction"),
                            score=100 if doc_country == e.get("jurisdiction") else 0))
        rows.append(compare("ico_in_text", "GLEIF registeredAs", " ".join(data["icos"]), ico,
                            score=100 if ico in data["icos"] else 0))
        rows.append(gleif_parent_check(lei, "direct", strip_location(data.get("parent_name")), end))
        rows.append(gleif_parent_check(lei, "ultimate", strip_location(data.get("ultimate_parent_name")), end))

    # --- IČO: z GLEIF (registeredAs), inak jediné platné IČO v texte
    if not ico and len(data["icos"]) == 1:
        ico = data["icos"][0]

    # --- RPO
    rpo = apis.rpo_entity(ico) if ico else None
    if ico:
        rows.append(compare("ico_exists", "RPO", ico, rpo["identifiers"][0]["value"] if rpo else None,
                            score=100 if rpo else 0))
    if rpo:
        # "Všeobecná úverová banka, a.s.; skrátený názov: VÚB, a.s." -> oficiálny názov je časť pred ";"
        names = [n["value"].split(";")[0] for n in apis.valid_at(rpo.get("fullNames"), end)]
        rows.append(compare("name", "RPO", data.get("name"), names[0] if names else None,
                            score=company_score(data.get("name"), names)))
        addrs = [rpo_address(a) for a in apis.valid_at(rpo.get("addresses"), end)]
        rows.append(compare("address", "RPO", data.get("registered_address"), addrs[0] if addrs else None,
                            score=address_score(data.get("registered_address"), addrs[0] if addrs else None)))
        forms = [f["value"]["value"] for f in apis.valid_at(rpo.get("legalForms"), end)]
        rows.append(compare("legal_form", "RPO", data.get("legal_form"), forms[0] if forms else None,
                            score=legal_form_score(data.get("legal_form"), forms)))

        equities = [q for q in apis.valid_at(rpo.get("equities"), end) if "value" in q]
        reg_capital = equities[0]["value"] if equities else None
        doc_capital = data.get("issued_capital")
        score = None
        if doc_capital is not None and reg_capital is not None:
            # fakt je zaokrúhlený (decimals=-3 -> na tisíce eur): rozdiel do polovice zaokrúhlenia je zhoda
            dec = str(data["issued_capital_decimals"])
            dec = int(dec) if dec.lstrip("-").isdigit() else 0
            score = 100 if abs(doc_capital - reg_capital) <= 0.5 * 10 ** (-dec) + 0.01 else 0
        rows.append(compare("issued_capital", "RPO", doc_capital, reg_capital, score=score))

        regs = [n["value"] for n in (rpo.get("sourceRegister") or {}).get("registrationNumbers", [])]
        found = data["court_registrations"]
        same = {r.upper() for r in regs} & {f.upper() for f in found}
        # v správe býva aj zápis dcérskych spoločností - zhoda = zápis banky je medzi nájdenými
        rows.append(compare("court_registration", "RPO", " ".join(found), " ".join(regs), score=100 if same else 0,
                            status=None if same else "not_in_document"))

        members = [b["personName"] for b in apis.valid_at(rpo.get("statutoryBodies"), end) if b.get("personName")]
        text = " " + normalize(data["text"]) + " "
        def in_text(p):
            given, family = " ".join(p.get("givenNames", [])), " ".join(p.get("familyNames", []))
            return any(f" {normalize(x)} " in text for x in (f"{given} {family}", f"{family} {given}"))
        found_m = [p["formatedName"] for p in members if in_text(p)]
        rows.append(compare("statutory_body", "RPO", f"{len(found_m)} z {len(members)} mien v texte",
                            "; ".join(sorted(p["formatedName"] for p in members)),
                            score=round(100 * len(found_m) / len(members)) if members else None))

    # --- RÚZ
    if ico:
        unit = ruz_api.unit_by_ico(ico)
        if unit:
            ruz_name = (unit.get("nazovUJ") or "").split(";")[0]
            rows.append(compare("name", "RÚZ", data.get("name"), ruz_name,
                                score=company_score(data.get("name"), [ruz_name])))
            addr = f"{unit.get('ulica', '')}, {unit.get('psc', '')} {unit.get('mesto', '')}"
            rows.append(compare("address", "RÚZ", data.get("registered_address"), addr,
                                score=address_score(data.get("registered_address"), addr)))

    # --- VIES
    for vat in data["vat"]:
        v = apis.vies_check(vat)
        rows.append(compare("vat_valid", "VIES", vat, "valid" if v and v.get("valid") else "invalid",
                            score=100 if v and v.get("valid") else 0))
    return rows, ico


def verify_filing(lei: str, sha256: str, period_end: str) -> dict:
    """Je naše podanie aj v databáze filings.xbrl.org a čo hlási ich validátor?

    Zhoda podľa SHA-256 = ten istý súbor. Ak sa nenájde, hľadáme podanie za to isté obdobie
    (filings.xbrl.org má často len jednu verziu, alebo balík inak zabalený)."""
    filings = apis.xbrl_filings(lei) if lei else []
    hit = next((f for f in filings if f.get("sha256") == sha256), None)
    how = "same file"
    if not hit:
        hit = next((f for f in filings if f.get("period_end") == period_end), None)
        how = "same period, other file"
    if not hit:
        return compare("esef_filing", "filings.xbrl.org", sha256[:12], None)
    value = (f"{how}: errors={hit['error_count']} warnings={hit['warning_count']} "
             f"inconsistencies={hit['inconsistency_count']}")
    return compare("esef_filing", "filings.xbrl.org", sha256[:12], value, score=100 if how == "same file" else 90)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    docs = esef_documents()
    rows, extracted = [], []
    for doc in docs.itertuples():
        path = ROOT / doc.organized_path
        data = extract(path)
        checks, ico = verify(data)
        checks.append(verify_filing(data.get("lei"), hashlib.sha256(path.read_bytes()).hexdigest(), data["period_end"]))
        checks.append(compare("period_end", "RÚZ (metadáta podania)", data["period_end"][:7], doc.period_to,
                              score=100 if data["period_end"][:7] == doc.period_to else 0))
        for c in checks:
            rows.append({"document": path.stem, "bank": doc.bank, "year": doc.year,
                         "submission_no": doc.submission_no} | c)
        extracted.append({"document": path.stem, "bank": doc.bank, "year": doc.year, "ico": ico}
                         | {k: (" ".join(v) if isinstance(v, list) else v) for k, v in data.items() if k != "text"})
        bad = [f"{c['field']}@{c['register']}" for c in checks if c["status"] == "mismatch"]
        print(f"{path.stem:50s} ok={sum(c['status'] == 'ok' for c in checks):2d} mismatch={bad}", flush=True)

    df = pd.DataFrame(rows)
    df.to_csv(OUT_DIR / "checks.csv", index=False, encoding="utf-8")
    pd.DataFrame(extracted).to_csv(OUT_DIR / "extracted.csv", index=False, encoding="utf-8")
    summary = df.groupby(["field", "register"])["status"].value_counts().unstack(fill_value=0)
    summary.to_csv(OUT_DIR / "summary.csv", encoding="utf-8")
    print("\n" + summary.to_string())


if __name__ == "__main__":
    main()
