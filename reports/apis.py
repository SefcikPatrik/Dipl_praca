"""Klienti verejných API na overenie údajov o spoločnosti (okrem RÚZ, ten je v ruz_api.py).

  GLEIF              https://api.gleif.org/api/v1          LEI: názov, adresa, právna forma, IČO (registeredAs),
                                                           stav LEI, materská a hlavná materská spoločnosť
  RPO (ŠÚ SR)        https://api.statistics.sk/rpo/v1      IČO: názov, adresa, právna forma, základné imanie,
                                                           štatutárny orgán, obchodný register, SK NACE, história
  VIES (EK)          https://ec.europa.eu/taxation_customs/vies/rest-api   IČ DPH: platnosť, názov, adresa
  filings.xbrl.org   https://filings.xbrl.org/api          ESEF podania: počet chýb, varovaní a nesúladov súčtov
                                                           z validátora Arelle

Odpovede sa ukladajú do results/reports/api_cache/ (JSON). Opakované spustenie tak dáva rovnaké výsledky
a nezaťažuje servery; na obnovenie stačí cache zmazať.
"""
import hashlib
import json
import time

import requests

from ocr.engines import ROOT

CACHE_DIR = ROOT / "results" / "reports" / "api_cache"
GLEIF = "https://api.gleif.org/api/v1"
RPO = "https://api.statistics.sk/rpo/v1"
VIES = "https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number"
FILINGS = "https://filings.xbrl.org/api"

_session = requests.Session()
_session.headers["User-Agent"] = "DP-research (diploma thesis, STU)"


def _cached(name: str, fetch):
    """Výsledok fetch() uložený pod menom name; None (nenájdené) sa ukladá tiež."""
    key = hashlib.sha1(name.encode()).hexdigest()[:16]
    path = CACHE_DIR / f"{name.split('/')[0]}_{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    data = fetch()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    time.sleep(0.2)
    return data


def _get_json(url, params=None, ok_missing=(404,)):
    r = _session.get(url, params=params, timeout=60)
    if r.status_code in ok_missing:
        return None
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------- GLEIF

def gleif_record(lei: str) -> dict | None:
    return _cached(f"gleif/{lei}", lambda: _get_json(f"{GLEIF}/lei-records/{lei}"))


def gleif_parent(lei: str, kind: str = "direct") -> dict | None:
    """Materská spoločnosť podľa GLEIF (kind = direct / ultimate). None, ak ju GLEIF nemá (alebo nie je)."""
    return _cached(f"gleif/{lei}/{kind}", lambda: _get_json(f"{GLEIF}/lei-records/{lei}/{kind}-parent"))


def gleif_by_ico(ico: str, country: str = "SK") -> str | None:
    """LEI podľa IČO (GLEIF eviduje registračné číslo v registri ako registeredAs)."""
    def fetch():
        data = _get_json(f"{GLEIF}/lei-records", {"filter[entity.registeredAs]": ico,
                                                   "filter[entity.legalAddress.country]": country})
        hits = (data or {}).get("data", [])
        return hits[0]["id"] if hits else None
    return _cached(f"gleif/ico/{ico}", fetch)


def gleif_relationship(lei: str, kind: str = "direct") -> dict | None:
    """Vzťah k materskej spoločnosti aj s obdobím platnosti (periods: RELATIONSHIP_PERIOD.startDate)."""
    def fetch():
        data = _get_json(f"{GLEIF}/lei-records/{lei}/{kind}-parent-relationship")
        return data["data"]["attributes"]["relationship"] if data else None
    return _cached(f"gleif/{lei}/{kind}-relationship", fetch)


def gleif_legal_form(code: str) -> dict | None:
    """Názov právnej formy podľa kódu ELF (ISO 20275), napr. 2EEG = akciová spoločnosť."""
    return _cached(f"gleif/elf/{code}", lambda: _get_json(f"{GLEIF}/entity-legal-forms/{code}"))


# ---------------------------------------------------------------- RPO

def rpo_entity(ico: str) -> dict | None:
    """Aktuálny záznam z RPO (aj s históriou údajov); pobočky so zhodným IČO a zaniknuté záznamy vynecháme."""
    def fetch():
        found = _get_json(f"{RPO}/search", {"identifier": ico})
        current = [r for r in (found or {}).get("results", []) if not r.get("termination")]
        if not current:
            return None
        return _get_json(f"{RPO}/entity/{current[0]['id']}",
                         {"showHistoricalData": "true", "showOrganizationUnits": "false"})
    return _cached(f"rpo/{ico}", fetch)


def valid_at(items: list[dict], date: str) -> list[dict]:
    """Položky RPO platné k dátumu (validFrom <= date <= validTo)."""
    return [i for i in items or [] if i.get("validFrom", "0000") <= date <= i.get("validTo", "9999")]


# ---------------------------------------------------------------- VIES

def vies_check(vat: str) -> dict | None:
    """Overenie IČ DPH (napr. 'SK2020411811') v systéme VIES Európskej komisie."""
    country, number = vat[:2], vat[2:]

    def fetch():
        r = _session.post(VIES, json={"countryCode": country, "vatNumber": number}, timeout=60)
        r.raise_for_status()
        return r.json()
    return _cached(f"vies/{vat}", fetch)


# ---------------------------------------------------------------- filings.xbrl.org

def xbrl_filings(lei: str) -> list[dict]:
    """Všetky ESEF podania danej spoločnosti v databáze filings.xbrl.org (aj s výsledkom validácie)."""
    def fetch():
        flt = json.dumps([{"name": "entity", "op": "has", "val": {"name": "identifier", "op": "eq", "val": lei}}])
        data = _get_json(f"{FILINGS}/filings", {"filter": flt, "page[size]": 100})
        return [d["attributes"] | {"id": d["id"]} for d in (data or {}).get("data", [])]
    return _cached(f"filings/{lei}", fetch)
