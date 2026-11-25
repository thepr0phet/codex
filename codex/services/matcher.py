"""Preset matching for to-do task names."""

import re
from difflib import SequenceMatcher
from typing import Any


_MINIMUM_MATCH_SCORE = 0.4


def _normalized_name(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


def suggest_preset(
    task_name: str,
    presets: list[dict[str, Any]],
    *,
    minimum_score: float = _MINIMUM_MATCH_SCORE,
) -> dict[str, Any] | None:
    """Return the strongest token/fuzzy match when it clears the threshold."""
    task = _normalized_name(task_name)
    if not task:
        return None
    task_tokens = set(task.split())
    matches: list[tuple[float, dict[str, Any]]] = []

    for preset in presets:
        name = _normalized_name(preset.get("name", ""))
        if not name:
            continue
        preset_tokens = set(name.split())
        overlap = len(task_tokens & preset_tokens) / len(task_tokens | preset_tokens)
        fuzzy = SequenceMatcher(None, task, name).ratio()
        score = overlap * 0.6 + fuzzy * 0.4
        matches.append((score, preset))

    if not matches:
        return None
    score, preset = max(
        matches,
        key=lambda item: (item[0], item[1]["name"].casefold()),
    )
    if score < minimum_score:
        return None
    return {**preset, "match_score": round(score, 3)}
