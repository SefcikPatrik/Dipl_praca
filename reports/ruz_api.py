"""Klient pre verejné API Registra účtovných závierok (registeruz.sk).

Dokumentácia: https://www.registeruz.sk/cruz-public/home/api
API vracia JSON; prílohy (PDF, ZIP) sa sťahujú cez webovú URL mimo API.
"""
import time
from pathlib import Path

import requests

BASE = "https://www.registeruz.sk/cruz-public"
API = f"{BASE}/api"

_session = requests.Session()
_session.headers["User-Agent"] = "DP-research (diploma thesis, STU)"


def _get(url: str, params=None, retries=3, **kwargs) -> requests.Response:
    for attempt in range(retries):
        try:
            r = _session.get(url, params=params, timeout=60, **kwargs)
            r.raise_for_status()
            time.sleep(0.2)   # šetrne k verejnému serveru
            return r
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def find_unit_id(ico: str) -> int | None:
    """ID účtovnej jednotky podľa IČO (alebo None, ak v registri nie je)."""
    ids = _get(f"{API}/uctovne-jednotky", {"zmenene-od": "2000-01-01", "ico": ico}).json()["id"]
    return ids[0] if ids else None


def unit_detail(unit_id: int) -> dict:
    return _get(f"{API}/uctovna-jednotka", {"id": unit_id}).json()


def unit_by_ico(ico: str) -> dict | None:
    unit_id = find_unit_id(ico)
    return unit_detail(unit_id) if unit_id else None


def annual_report(report_id: int) -> dict:
    return _get(f"{API}/vyrocna-sprava", {"id": report_id}).json()


def download_attachment(attachment_id: int, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    r = _get(f"{BASE}/domain/financialreport/attachment/{attachment_id}", stream=True)
    with open(target, "wb") as f:
        for chunk in r.iter_content(1 << 20):
            f.write(chunk)
    return target
