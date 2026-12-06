"""Number guard: every number the LLM writes must come from the engine response.

The LLM may format numbers (92% for 0.92, 4.100 for 4100) but never invent them.
"""

import re

_NUMBER = re.compile(r"\d[\d.,]*\d|\d")


def parse_number(token: str) -> float:
    """Parse Spanish (1.530,75) and English (1,530.75) formats; a lone 'a.bcd' is thousands."""
    if "." in token and "," in token:
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "," in token:
        token = token.replace(",", ".") if token.count(",") == 1 else token.replace(",", "")
    elif "." in token and (token.count(".") > 1 or re.fullmatch(r"\d{1,3}(\.\d{3})+", token)):
        token = token.replace(".", "")
    return float(token)


def _forms(value: float) -> set[float]:
    return {round(value, 4), float(round(value)), round(value, 1), round(value, 2)}


def _collect(node, key: str, out: set[float]) -> None:
    if isinstance(node, bool):
        return
    if isinstance(node, (int, float)):
        out |= _forms(node)
        if key.startswith("probability_"):
            out |= _forms(node * 100)
    elif isinstance(node, str):
        out |= {round(parse_number(token), 4) for token in _NUMBER.findall(node)}
    elif isinstance(node, dict):
        for child_key, child in node.items():
            _collect(child, child_key, out)
    elif isinstance(node, list):
        for child in node:
            _collect(child, key, out)


def allowed_numbers(response: dict, extra_texts: list[str] | None = None) -> set[float]:
    """Numbers the narration may use: those in the response, percentages derived from
    probabilities, date components, and digits inside `extra_texts` (item names and codes)."""
    allowed: set[float] = set()
    _collect(response, "", allowed)
    for text in extra_texts or []:
        allowed |= {round(parse_number(token), 4) for token in _NUMBER.findall(text)}
    return allowed


_ENGLISH = {"the", "and", "with", "order", "you", "your", "of", "to", "is", "will", "probability",
            "cost", "expected", "recommend", "should", "units", "on", "for", "it"}
_SPANISH = {"el", "la", "de", "que", "y", "con", "pedir", "para", "es", "un", "una", "los", "las",
            "por", "costo", "probabilidad", "recomiendo", "del", "se", "sin"}
_WORD = re.compile(r"[a-záéíóúñü]+")


def looks_spanish(text: str) -> bool:
    """Cheap language check: more Spanish than English function words.
    Words both languages use (such as "stock") are left out of both lists.
    """
    words = _WORD.findall(text.lower())
    spanish = sum(word in _SPANISH for word in words)
    english = sum(word in _ENGLISH for word in words)
    return spanish > english


def unknown_numbers(text: str, allowed: set[float]) -> list[str]:
    return [token for token in _NUMBER.findall(text) if round(parse_number(token), 4) not in allowed]
