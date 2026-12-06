"""Apply `decision.json` (a calibrated decision rule) to classifier logits.

Two shapes are supported and both are fitted on the validation split only:

* legacy `{"bias": b, "target_class": "no_error"}` - one additive offset on one class
* `{"biases": {"security": -0.5, ...}}` - one offset per class, from coordinate ascent

Old checkpoints that only carry `bias` keep working unchanged, which is why this lives in one
module: the backend and the evaluation scripts must apply the *same* rule, or the reported
probe score stops describing what the product does.
"""

from __future__ import annotations

import json
from pathlib import Path


def load_decision(adapter_dir: str | Path) -> dict:
    path = Path(adapter_dir) / "decision.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def offsets_for(decision: dict, labels: dict[int, str]) -> dict[int, float]:
    """Resolve a decision payload into {class_index: additive offset}."""
    offsets: dict[int, float] = {}
    per_class = decision.get("biases") or {}
    for name, value in per_class.items():
        index = next((i for i, label in labels.items() if label == name), None)
        if index is not None and value:
            offsets[index] = float(value)
    legacy_bias = float(decision.get("bias") or 0.0)
    if legacy_bias:
        target = decision.get("target_class", "no_error")
        index = next((i for i, label in labels.items() if label == target), None)
        if index is not None:
            offsets[index] = offsets.get(index, 0.0) + legacy_bias
    return offsets


def describe(decision: dict) -> str:
    parts = [f"{name} {value:+.2f}" for name, value in (decision.get("biases") or {}).items() if value]
    if decision.get("bias"):
        parts.append(f"{decision.get('target_class', 'no_error')} {float(decision['bias']):+.2f}")
    return "; ".join(parts)
