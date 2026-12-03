"""Rozpoznanie formátu stiahnutých príloh a vybalenie ESEF balíkov z vnorených kontajnerov.

Banky podávajú ESEF rôzne:
  * priamo ESEF balík (ZIP s META-INF a reports/*.xhtml)               - napr. Tatra banka 2021-2024
  * ZIP s vnoreným .xbri balíkom (RÚZ od 2025)                           - Tatra banka 2025
  * podpisový kontajner ASiC-E (mimetype + META-INF/signatures*.xml),
    v ktorom je ESEF ZIP; niekedy ešte zabalený v ďalšom ZIP-e            - VÚB
  * ZIP len so samotným .xhtml (bez META-INF a taxonómie)                - ČSOB 2021
"""
import io
import zipfile
from pathlib import Path

CONTAINER_SUFFIXES = (".zip", ".xbri", ".asice", ".sce")
MAX_DEPTH = 4


def _find_esef(data: bytes, chain: tuple, depth=0):
    """Rekurzívne hľadá ZIP, ktorý priamo obsahuje .xhtml. Vracia (bajty balíka, reťaz kontajnerov) alebo None."""
    if depth > MAX_DEPTH or not zipfile.is_zipfile(io.BytesIO(data)):
        return None
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if any(n.lower().endswith(".xhtml") for n in names):
            return data, chain
        for name in names:
            if name.lower().endswith(CONTAINER_SUFFIXES):
                found = _find_esef(z.read(name), chain + (Path(name).suffix.lower(),), depth + 1)
                if found:
                    return found
    return None


def find_esef_package(path: Path):
    """Vráti (bajty ESEF balíka, reťaz vnorenia ako text) alebo None, ak súbor ESEF neobsahuje."""
    found = _find_esef(path.read_bytes(), ())
    if found is None:
        return None
    data, chain = found
    return data, ">".join(chain)


def detect_format(path: Path) -> tuple[str, str]:
    """Určí formát podľa obsahu súboru (nie podľa prípony).

    Vracia (formát, reťaz vnorenia):
      pdf       - PDF bez tagov
      esef      - ESEF balík priamo v stiahnutom súbore
      esef_nested - ESEF balík vnorený v inom kontajneri (ZIP/ASiC-E)
      zip_pdf   - ZIP s PDF súbormi (bez ESEF)
      other     - niečo iné
    """
    with open(path, "rb") as f:
        head = f.read(4)
    if head.startswith(b"%PDF"):
        return "pdf", ""
    if not zipfile.is_zipfile(path):
        return "other", ""
    found = find_esef_package(path)
    if found:
        _, chain = found
        return ("esef_nested" if chain else "esef"), chain
    names = [n.lower() for n in zipfile.ZipFile(path).namelist()]
    if any(n.endswith(".pdf") for n in names):
        return "zip_pdf", ""
    return "other", ""
