"""Metriky kvality OCR: CER, WER a úspešnosť na znakoch s diakritikou."""
import re
import unicodedata
from collections import Counter

import jiwer
from rapidfuzz.distance import Levenshtein

DIACRITICS = set("áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ")

_REPLACEMENTS = str.maketrans({
    " ": " ", " ": " ", " ": " ",   # nedeliteľné a úzke medzery
    "„": '"', "“": '"', "”": '"', "‚": "'", "‘": "'", "’": "'",
    "–": "-", "—": "-", "−": "-",
    "•": "", "●": "", "○": "", "": "", "": "",   # odrážky (aj z Wordu)
})


def normalize(text: str) -> str:
    """Zjednotí zápis textu, aby sme merali chyby OCR, nie rozdiely vo formátovaní."""
    text = unicodedata.normalize("NFC", text)
    text = text.translate(_REPLACEMENTS)
    text = text.replace("ﬁ", "fi").replace("ﬂ", "fl")
    return re.sub(r"\s+", " ", text).strip()


def strip_diacritics(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def cer(reference: str, hypothesis: str) -> float:
    return Levenshtein.distance(reference, hypothesis) / max(len(reference), 1)


def wer(reference: str, hypothesis: str) -> float:
    return jiwer.wer(reference, hypothesis) if reference else 0.0


def diacritics_recall(reference: str, hypothesis: str) -> tuple[int, int]:
    """Koľko znakov s diakritikou z referencie OCR prečítalo presne.

    Texty zarovnáme Levenshteinom a pozrieme sa, ktoré pozície referencie
    zostali nezmenené (operácia 'equal'). Vracia (správne, celkovo).
    """
    correct = 0
    for op in Levenshtein.opcodes(reference, hypothesis):
        if op.tag == "equal":
            correct += sum(c in DIACRITICS for c in reference[op.src_start:op.src_end])
    total = sum(c in DIACRITICS for c in reference)
    return correct, total


def bag_of_words_f1(reference: str, hypothesis: str) -> float:
    """F1 na slovách bez ohľadu na ich poradie.

    CER/WER penalizujú aj iné poradie čítania (napr. stĺpec s číslami odsekov
    vypísaný naraz). Táto metrika meria len to, či boli slová prečítané správne.
    """
    ref_words, hyp_words = Counter(reference.split()), Counter(hypothesis.split())
    matched = sum((ref_words & hyp_words).values())
    if not matched:
        return 0.0
    precision = matched / sum(hyp_words.values())
    recall = matched / sum(ref_words.values())
    return 2 * precision * recall / (precision + recall)


def evaluate(reference: str, hypothesis: str) -> dict:
    ref, hyp = normalize(reference), normalize(hypothesis)
    ref_plain, hyp_plain = strip_diacritics(ref), strip_diacritics(hyp)
    correct, total = diacritics_recall(ref, hyp)
    return {
        "chars": len(ref),
        "char_errors": Levenshtein.distance(ref, hyp),
        "char_errors_no_diacritics": Levenshtein.distance(ref_plain, hyp_plain),
        "cer": cer(ref, hyp),
        "wer": wer(ref, hyp),
        "bow_f1": bag_of_words_f1(ref, hyp),
        "diacritics_correct": correct,
        "diacritics_total": total,
    }
