"""Regression guards for the two bugs found while verifying checkpoint loading.

Both were silent in the worst way: the files existed, the sizes looked right, and nothing raised
until something actually tried to load them.

1. `codet5-v5/adapter/tokenizer_config.json` stored `extra_special_tokens` as a bare list. Older
   transformers wrote that shape; transformers 4.5x expects a dict and died with
   `AttributeError: 'list' object has no attribute 'keys'`. The adapter was therefore unusable while
   its metrics file claimed it had been evaluated.

2. `codebert-v2/adapter` had weights and a classifier head but no `label_map.json`, so its output
   indices could not be mapped to class names -- it loaded and then failed at prediction time.

The tests below do not need torch: they validate the adapter *files*, which is where both faults
lived, so they keep working on a machine without the ML stack.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECKPOINTS = ROOT / "ml" / "checkpoints"
LABEL_CLASSES = {"syntax", "runtime", "logic", "security", "no_error"}


def _adapters() -> list[Path]:
    if not CHECKPOINTS.is_dir():
        return []
    return sorted(p / "adapter" for p in CHECKPOINTS.iterdir()
                  if (p / "adapter" / "adapter_model.safetensors").exists())


def test_at_least_one_adapter_ships_with_weights():
    assert _adapters(), "no adapter with weights on disk -- the AI claims in the docs would be false"


@pytest.mark.parametrize("adapter", _adapters(), ids=lambda p: p.parent.name)
def test_every_shipped_adapter_has_a_loadable_config(adapter: Path):
    config = json.loads((adapter / "adapter_config.json").read_text())
    assert config.get("base_model_name_or_path"), f"{adapter} has no base model recorded"
    assert config.get("r") or config.get("lora_alpha"), f"{adapter} is not a LoRA adapter"


@pytest.mark.parametrize("adapter", _adapters(), ids=lambda p: p.parent.name)
def test_tokenizer_config_uses_the_dict_shape_for_extra_special_tokens(adapter: Path):
    """The codet5-v5 bug: a list here makes AutoTokenizer raise instead of loading."""
    path = adapter / "tokenizer_config.json"
    if not path.exists():
        pytest.skip(f"{adapter.parent.name} ships no tokenizer_config.json")
    config = json.loads(path.read_text())
    extra = config.get("extra_special_tokens")
    assert extra is None or isinstance(extra, dict), (
        f"{adapter.parent.name}: extra_special_tokens must be a dict (name -> token); got "
        f"{type(extra).__name__}. Transformers >= 4.5x raises AttributeError on a list.")


@pytest.mark.parametrize("adapter", _adapters(), ids=lambda p: p.parent.name)
def test_every_classifier_adapter_can_name_its_classes(adapter: Path):
    """The codebert-v2 bug: weights without a label map load, then fail at prediction time."""
    if adapter.parent.name.startswith("codet5"):
        pytest.skip("seq2seq adapter: it generates text, it does not classify")
    path = adapter / "label_map.json"
    assert path.exists(), f"{adapter.parent.name} has no label_map.json, so its outputs are unnamed"
    labels = json.loads(path.read_text())
    assert set(labels.values()) == LABEL_CLASSES, f"{adapter.parent.name} label map is unexpected: {labels}"
    assert sorted(int(k) for k in labels) == list(range(len(LABEL_CLASSES))), (
        f"{adapter.parent.name} label indices are not contiguous from 0")


def test_the_derived_label_map_is_labelled_as_derived():
    """A copied file must say it was copied, or the next person thinks it was recovered."""
    if not (CHECKPOINTS / "codebert-v2" / "adapter" / "label_map.json").exists():
        pytest.skip("codebert-v2 was re-trained and now writes its own label map")
    note = CHECKPOINTS / "codebert-v2" / "adapter" / "label_map.PROVENANCE.md"
    assert note.exists(), "codebert-v2's label map is derived but carries no provenance note"
    text = note.read_text().lower()
    assert "derived" in text and "codebert-v2-balanced" in text, (
        "the provenance note must name the source adapter and say the file is derived")


def test_the_verified_load_artifact_matches_what_is_on_disk():
    """If checkpoints are added or removed, the recorded verification is stale and must be rerun."""
    artifact = ROOT / "reports" / "evaluation" / "checkpoint_load_verified.json"
    if not artifact.exists():
        pytest.skip("run scripts/verify_checkpoints.py to produce the artifact")
    recorded = json.loads(artifact.read_text())["checkpoints"]
    with_weights = {a.parent.name for a in _adapters()}
    recorded_with_weights = {name for name, row in recorded.items()
                             if row.get("status") == "loaded_and_ran"}
    missing = with_weights - recorded_with_weights
    assert not missing, (
        f"{sorted(missing)} have weights on disk but are not recorded as verified; "
        f"re-run: python3 scripts/verify_checkpoints.py")
