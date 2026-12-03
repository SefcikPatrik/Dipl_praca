"""Krok 1: stiahnutie výročných správ bánk z Registra účtovných závierok.

Sťahujeme len ročné dokumenty (obdobie január–december) od zvoleného roku.
O každom súbore zapíšeme riadok do data/reports/manifest.csv (typ, rok,
formát, veľkosť, SHA-256...). Už stiahnuté súbory sa znova nesťahujú.

Spustenie:
    .venv\\Scripts\\python -m reports.download                       # všetky banky od roku 2019
    .venv\\Scripts\\python -m reports.download --banks tatra slsp --from-year 2021
"""
import argparse
import hashlib
import re
import unicodedata
from pathlib import Path

import pandas as pd

from ocr.engines import ROOT
from reports import ruz_api
from reports.banks import BANKS
from reports.packages import detect_format

DATA_DIR = ROOT / "data" / "reports"
RAW_DIR = DATA_DIR / "raw"
MANIFEST = DATA_DIR / "manifest.csv"

ANNUAL_TYPES = {"Ročná finančná správa", "Individuálna výročná správa", "Konsolidovaná výročná správa"}


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_reports(bank: str, ico: str, from_year: int):
    """Vráti metadáta ročných výročných správ banky (bez sťahovania súborov)."""
    unit = ruz_api.unit_by_ico(ico)
    if unit is None:
        print(f"{bank}: IČO {ico} sa v registri nenašlo")
        return
    for report_id in unit.get("idVyrocnychSprav", []):
        report = ruz_api.annual_report(report_id)
        period_from, period_to = report.get("obdobieOd", ""), report.get("obdobieDo", "")
        year = int(period_to[:4]) if period_to else 0
        full_year = period_from.endswith("-01") and period_to.endswith("-12")
        if report.get("typ") not in ANNUAL_TYPES or not full_year or year < from_year:
            continue
        for attachment in report.get("prilohy", []):
            yield {
                "bank": bank, "ico": ico, "entity_name": unit.get("nazovUJ"),
                "report_id": report_id, "report_type": report["typ"], "year": year,
                "period_from": period_from, "period_to": period_to,
                "submitted": report.get("datumPodania"), "access": report.get("pristupnostDat"),
                "attachment_id": attachment["id"], "file_name": attachment.get("meno"),
                "mime_type": attachment.get("mimeType"), "size": attachment.get("velkostPrilohy"),
            }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--banks", nargs="+", default=list(BANKS), choices=list(BANKS))
    ap.add_argument("--from-year", type=int, default=2019)
    args = ap.parse_args()

    old = pd.read_csv(MANIFEST, dtype=str) if MANIFEST.exists() else pd.DataFrame()
    rows = []
    for bank in args.banks:
        for meta in collect_reports(bank, BANKS[bank], args.from_year):
            suffix = Path(meta["file_name"] or "").suffix.lower() or ".bin"
            target = RAW_DIR / bank / f"{meta['year']}_{slugify(meta['report_type'])}_{meta['attachment_id']}{suffix}"
            if target.exists() and target.stat().st_size == int(meta["size"] or -1):
                status = "cached"
            else:
                ruz_api.download_attachment(meta["attachment_id"], target)
                status = "downloaded"
            fmt, container = detect_format(target)
            meta.update(path=target.relative_to(ROOT).as_posix(), format=fmt, container=container,
                        sha256=sha256(target))
            rows.append(meta)
            print(f"{status:10s} {bank:9s} {meta['year']} {meta['report_type']:30s} "
                  f"{meta['format']:8s} {int(meta['size'] or 0) / 1e6:6.1f} MB", flush=True)

    new = pd.DataFrame(rows)
    if not old.empty:
        # staré riadky pre znovu stiahnuté prílohy nahradíme novými
        old = old[~old["attachment_id"].isin(new["attachment_id"].astype(str))]
        new = pd.concat([old, new.astype(str)], ignore_index=True)
    new = new.sort_values(["bank", "year", "report_type"])
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    new.to_csv(MANIFEST, index=False, encoding="utf-8")
    print(f"\nManifest: {MANIFEST} ({len(new)} súborov)")
    print(new.groupby(["format"]).size().to_string())


if __name__ == "__main__":
    main()
