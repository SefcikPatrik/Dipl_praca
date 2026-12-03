"""Ukladanie výsledkov tak, aby sa dali zlúčiť behy z rôznych prostredí (.venv a .venv-paddle)."""
from pathlib import Path

import pandas as pd


def merge_results(path: Path, new_rows: pd.DataFrame, engines: list[str]) -> pd.DataFrame:
    """Do existujúceho CSV doplní nové riadky; staré výsledky pre spustené enginy nahradí."""
    if path.exists():
        old = pd.read_csv(path, encoding="utf-8")
        new_rows = pd.concat([old[~old["engine"].isin(engines)], new_rows], ignore_index=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_rows.to_csv(path, index=False, encoding="utf-8")
    return new_rows
