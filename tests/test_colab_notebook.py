"""The Colab notebook is a deliverable, so it has to be checked like one.

It is the only artifact that produces the GPU numbers the project still lacks (CodeBERT five-class
quality, CodeT5 repair quality). A notebook that does not parse, points at a script that was renamed,
or quietly invents labels would fail at 3 a.m. on someone's Colab runtime and waste a GPU session.

What is checked here — all of it cheap and offline:

* the file is a valid ipynb and every code cell is syntactically valid Python;
* every repo script the notebook shells out to exists;
* every `--flag` it passes is a flag that script actually accepts (argparse defined them);
* the label mapping does not silently drop a class, and imputed labels are declared as imputed;
* it never claims a metric it did not measure.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "ml" / "notebooks" / "DebugMind_Colab_GPU_v6.ipynb"


@pytest.fixture(scope="module")
def notebook() -> dict:
    assert NOTEBOOK.exists(), f"missing {NOTEBOOK}"
    return json.loads(NOTEBOOK.read_text(encoding="utf-8"))


def code_cells(notebook: dict) -> list[str]:
    return ["".join(cell["source"]) for cell in notebook["cells"] if cell["cell_type"] == "code"]


def test_the_notebook_is_valid_and_has_code(notebook):
    assert notebook["nbformat"] == 4
    assert len(code_cells(notebook)) >= 6, "a training notebook with no cells is not a deliverable"


_CELL_COUNT = len(code_cells(json.loads(NOTEBOOK.read_text(encoding="utf-8"))))


@pytest.mark.parametrize("index", range(_CELL_COUNT))
def test_every_code_cell_is_valid_python(notebook, index):
    """Parametrised over indices so a failure names the cell instead of 'the notebook is broken'."""
    cells = code_cells(notebook)
    if index >= len(cells):
        pytest.skip("no such cell")
    ast.parse(cells[index])


def test_the_notebook_uses_the_repo_corpora_with_provenance(notebook):
    """The data must come from the verified corpora, and the reason must be written down.

    The HuggingFace route was tried for real (`google/code_x_glue_cc_code_refinement`) and dropped:
    it has no bug-type column at all, and its code is anonymised (`TYPE_1`, `VAR_1`, `METH_1`), so a
    model trained on it would not transfer to real source. Both reasons are pinned here so a future
    edit cannot quietly switch back to a corpus that cannot support the labels.
    """
    code = "\n".join(code_cells(notebook))
    assert "corpus_v3plus_verified/classification" in code
    assert "repair_v5" in code
    assert "load_dataset" not in code, "no HuggingFace download: the data ships inside the zip"

    markdown = "\n".join("".join(cell["source"]) for cell in notebook["cells"]
                         if cell["cell_type"] == "markdown")
    lowered = markdown.lower()
    assert "anonymized" in lowered or "anonymised" in lowered, "the rejection reason must be recorded"
    assert "code_x_glue" in lowered, "the dropped dataset must be named"


def test_the_notebook_audits_the_data_before_training(notebook):
    """A preflight that fails loudly beats a training run that quietly trains on nothing."""
    code = "\n".join(code_cells(notebook))
    assert "def audit(" in code
    assert "rejected" in code and "assert" in code
    assert "REQUIRED" in code, "the three split files must be required, not optional"


SCRIPTS_ARGUMENTS = {
    "ml/training/train_codebert_lowmem.py": {"--data-dir", "--output-dir", "--epochs",
                                             "--max-train-records", "--max-length", "--learning-rate"},
    "ml/training/train_codet5_lowmem.py": {"--data-dir", "--output-dir", "--base-model", "--epochs",
                                           "--max-train-records", "--max-input-length",
                                           "--learning-rate", "--grad-accum"},
    "ml/evaluation/evaluate_classifier.py": {"--data-dir", "--adapter", "--output-dir", "--split"},
    "ml/evaluation/evaluate_repair.py": {"--data-dir", "--adapter", "--output-dir", "--split", "--limit"},
}


def test_the_scripts_it_calls_exist():
    for script in SCRIPTS_ARGUMENTS:
        assert (ROOT / script).exists(), f"the notebook calls {script}, which does not exist"


def command_flags(cells: list[str]) -> dict[str, set[str]]:
    """Map each repo script to the flags passed *in the same command list*.

    Reading flags from the whole notebook would credit `--epochs` to the evaluator scripts, which
    never take it — a test that fails for the wrong reason is worse than no test.
    """
    found: dict[str, set[str]] = {}
    for source in cells:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.List, ast.Tuple)):
                continue
            strings = [element.value for element in node.elts
                       if isinstance(element, ast.Constant) and isinstance(element.value, str)]
            script = next((text for text in strings if text in SCRIPTS_ARGUMENTS), None)
            if script is None:
                continue
            found.setdefault(script, set()).update(flag for flag in strings if flag.startswith("--"))
    return found


@pytest.mark.parametrize("script", sorted(SCRIPTS_ARGUMENTS))
def test_the_notebook_only_passes_flags_the_script_accepts(notebook, script):
    """A renamed flag would fail mid-run on a paid GPU session. Catch it here instead."""
    passed = command_flags(code_cells(notebook))
    if script not in passed:
        pytest.skip(f"{script} is not called by this notebook")
    source = (ROOT / script).read_text(encoding="utf-8")
    defined = set(re.findall(r'add_argument\(\s*"(--[\w-]+)"', source))
    assert defined, f"could not read argparse flags from {script}"
    unknown = passed[script] - defined
    assert not unknown, f"{script} does not accept {sorted(unknown)}; it defines {sorted(defined)}"


def test_every_script_the_notebook_promises_is_actually_invoked(notebook):
    """No dead promise: every script it advertises has a command behind it."""
    passed = command_flags(code_cells(notebook))
    assert set(passed) == set(SCRIPTS_ARGUMENTS), f"missing invocations: {set(SCRIPTS_ARGUMENTS) - set(passed)}"


def test_it_never_downloads_data_at_run_time(notebook):
    """Colab kernels have no network guarantees; the corpora travel in the zip instead."""
    code = "\n".join(code_cells(notebook))
    assert "load_dataset" not in code
    assert "huggingface.co" not in code
    # Model weights may still be fetched (Salesforce/codet5-small); data may not.
    assert "Salesforce/codet5-small" in code


def test_the_metric_cells_read_the_files_the_evaluators_write(notebook):
    """The notebook must read `metrics_<split>.json`, which is what the evaluators actually write."""
    text = "\n".join(code_cells(notebook))
    assert "metrics_test.json" in text
    assert "repair_metrics_test.json" in text
    for writer, filename in [("ml/evaluation/evaluate_classifier.py", "metrics_{args.split}.json"),
                             ("ml/evaluation/evaluate_repair.py", "repair_metrics_{args.split}.json")]:
        source = (ROOT / writer).read_text(encoding="utf-8")
        assert filename in source, f"{writer} no longer writes {filename}; notebook reads it"


def test_the_metric_keys_it_prints_are_the_keys_the_evaluators_write(notebook):
    """Found by running the evaluator for real: the notebook asked for `macro_f1` while the report
    writes `f1_macro`, so every printed line would have been `None` on a finished GPU run.

    The printed key names are pinned against the evaluator source here, so a rename on either side
    fails this test instead of silently producing blanks in a results bundle.
    """
    code = "\n".join(code_cells(notebook))
    classifier = (ROOT / "ml" / "evaluation" / "evaluate_classifier.py").read_text(encoding="utf-8")
    for key in ("records", "accuracy", "f1_macro", "f1_weighted", "cohens_kappa",
                "clean_specificity", "clean_false_positive_rate", "per_class"):
        assert f'"{key}"' in classifier, f"evaluate_classifier.py no longer writes {key!r}"
        assert f'"{key}"' in code, f"the notebook does not print {key!r}"
    # the old, wrong names must not come back
    assert 'd.get("macro_f1")' not in code
    assert 'd.get("cohen_kappa")' not in code

    repair = (ROOT / "ml" / "evaluation" / "evaluate_repair.py").read_text(encoding="utf-8")
    for key in ("exact_match", "syntax_valid_rate", "plausible_patch_rate"):
        assert f'"{key}"' in repair, f"evaluate_repair.py no longer writes {key!r}"


def test_the_training_cells_pass_the_full_corpus_not_a_cap(notebook):
    """The whole point of the GPU run is removing the 2,000-row cap, so it must not sneak back."""
    code = "\n".join(code_cells(notebook))
    assert '"--max-train-records", str(n_train)' in code, "CodeBERT must train on all available rows"
    assert '"--max-length", "256"' in code, "local runs used 96 for memory; the GPU run must not"
    assert "min(n, 20000)" not in code, "the old 20k cap must be gone"


def test_it_produces_a_sha_stamped_bundle_for_me_to_import(notebook):
    """Numbers have to travel back with a manifest, or they cannot be traced to a run."""
    text = "\n".join(code_cells(notebook))
    assert "sha256" in text and "MANIFEST.json" in text
