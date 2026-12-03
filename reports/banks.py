"""Slovenské banky, ktorých výročné správy sťahujeme (IČO overené cez API registra)."""

BANKS = {
    "slsp": "00151653",          # Slovenská sporiteľňa, a.s.
    "vub": "31320155",           # Všeobecná úverová banka, a.s.
    "tatra": "00686930",         # Tatra banka, a.s.
    "csob": "36854140",          # Československá obchodná banka, a.s.
    "prima": "31575951",         # Prima banka Slovensko, a.s.
    "365bank": "31340890",       # 365.bank, a. s. (predtým Poštová banka)
    "szrb": "00682420",          # Slovenská záručná a rozvojová banka, a. s.
    "eximbanka": "35722959",     # Exportno-importná banka SR
    "penta": "31634419",         # Penta Bank, a. s.
    "otp": "31318916",           # OTP Banka Slovensko, a.s. (od 2021 súčasť ČSOB)
}
# Pobočky zahraničných bánk (napr. UniCredit) vynechávame: ich dokumenty nie sú vo verejnej časti registra.
