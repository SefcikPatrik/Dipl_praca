"""Krok 1b: roztriedenie stiahnutých správ do dvoch oddelených priečinkov.

    data/reports/pdf_only/      - dokumenty bez XBRL tagov (PDF): čítajú sa len cez OCR / text z PDF
    data/reports/esef_tagged/   - balíky ESEF (XHTML + XBRL tagy): dajú sa čítať aj cez tagy

Vnorené balíky (ZIP s .xbri, takto RÚZ podáva ESEF od roku 2025) rozbalíme,
aby bol v esef_tagged/ vždy priamo ESEF balík.

Súbory sa do priečinkov nekopírujú, ale vytvárajú sa hardlinky (na NTFS nezaberajú
miesto navyše); ak to nejde, súbor sa skopíruje.

Ďalej doplníme do manifestu stĺpec submission_no: poradie podania toho istého
dokumentu (banka, rok, typ). Hodnota > 1 znamená opravené / znovu podané verzie.

Spustenie:  .venv\\Scripts\\python -m reports.organize
"""
import os
import shutil
from pathlib import Path

import pandas as pd

from ocr.engines import ROOT
from reports.download import DATA_DIR, MANIFEST
from reports.packages import detect_format, find_esef_package

FOLDERS = {"pdf": "pdf_only", "zip_pdf": "pdf_only", "esef": "esef_tagged", "esef_nested": "esef_tagged"}


def link_or_copy(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def extract_esef(src: Path, dst: Path) -> Path:
    """Z vnoreného kontajnera (ZIP s .xbri, ASiC-E...) uloží samotný ESEF balík ako .zip."""
    data, _ = find_esef_package(src)
    dst = dst.with_suffix(".zip")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return dst


def main():
    df = pd.read_csv(MANIFEST, dtype=str)
    # formát určíme znova (detekcia sa mohla zlepšiť od stiahnutia)
    detected = [detect_format(ROOT / p) for p in df["path"]]
    df["format"] = [f for f, _ in detected]
    df["container"] = [c for _, c in detected]

    # poradie podania toho istého dokumentu (opravy / opätovné podania)
    key = ["bank", "year", "report_type"]
    df["submission_no"] = df.groupby(key)["submitted"].rank(method="dense").astype(int)
    df["submissions_total"] = df.groupby(key)["report_id"].transform("nunique")

    organized = []
    for row in df.itertuples():
        folder = FOLDERS.get(row.format)
        if folder is None:
            organized.append("")
            continue
        src = ROOT / row.path
        name = f"{row.bank}_{row.year}_{Path(row.path).stem.split('_', 1)[1]}{src.suffix}"
        dst = DATA_DIR / folder / row.bank / name
        if row.format == "esef_nested":
            dst = extract_esef(src, dst)
        else:
            link_or_copy(src, dst)
        organized.append(dst.relative_to(ROOT).as_posix())

    df["organized_path"] = organized
    df.to_csv(MANIFEST, index=False, encoding="utf-8")

    print(df.groupby(["format"]).size().rename("súbory").to_string(), "\n")
    print("Počet dokumentov podľa priečinka a roka:")
    df["folder"] = df["format"].map(FOLDERS)
    print(df.pivot_table(index="folder", columns="year", values="report_id", aggfunc="count", fill_value=0).to_string())
    repeated = df[df["submissions_total"].astype(int) > 1]
    print(f"\nDokumenty podané viackrát (možné opravené verzie): {repeated.groupby(key).ngroups}")
    print(repeated[["bank", "year", "report_type", "submitted", "submission_no", "format"]].to_string(index=False))


if __name__ == "__main__":
    main()
