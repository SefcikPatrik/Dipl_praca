"""Rozbalí XHTML (a obrázky) z každého ESEF balíka, aby sa správa dala otvoriť v prehliadači.

Výstup: data/reports/esef_view/<názov balíka>/<súbor>.xhtml

Spustenie:
    .venv\\Scripts\\python -m reports.extract_xhtml
"""
import io
import zipfile
from pathlib import Path

from reports.packages import find_esef_package

ROOT = Path(__file__).resolve().parents[1]
ESEF_DIR = ROOT / "data" / "reports" / "esef_tagged"
VIEW_DIR = ROOT / "data" / "reports" / "esef_view"


def extract(package: Path) -> Path | None:
    found = find_esef_package(package)
    data = found[0] if found else package.read_bytes()
    target = VIEW_DIR / package.stem
    xhtml = None
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        # niektoré ZIP (napr. ČSOB 2021) majú XHTML priamo v koreni, bez priečinka reports/
        in_reports = [n for n in names if "/reports/" in n.lower()]
        names = in_reports or names
        for name in names:
            out = target / Path(name).name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(name))
            if name.lower().endswith((".xhtml", ".html")):
                xhtml = out
    return xhtml


def main():
    for package in sorted(ESEF_DIR.glob("*/*.zip")):
        xhtml = extract(package)
        print(package.stem, "->", xhtml.relative_to(ROOT).as_posix() if xhtml else "no ESEF")


if __name__ == "__main__":
    main()
