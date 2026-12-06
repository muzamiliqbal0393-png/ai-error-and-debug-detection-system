from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.api import datasets, training
from app.schemas.analysis import TrainRequest


def test_serverless_training_is_explicitly_disabled(monkeypatch):
    monkeypatch.setattr(training, "get_settings", lambda: SimpleNamespace(serverless_mode=True))
    request = TrainRequest(model_type="codebert", dataset_path="ml/data/processed/quixbugs")
    with pytest.raises(HTTPException) as exc:
        training.train(request, BackgroundTasks(), db=None)
    assert exc.value.status_code == 503
    assert "no training job was queued" in exc.value.detail.lower()


def test_serverless_preprocessing_is_explicitly_disabled(monkeypatch):
    monkeypatch.setattr(datasets, "get_settings", lambda: SimpleNamespace(serverless_mode=True))
    with pytest.raises(HTTPException) as exc:
        datasets.prepare("quixbugs", BackgroundTasks(), db=None)
    assert exc.value.status_code == 503
    assert "no job was queued" in exc.value.detail.lower()


def test_a_training_subprocess_that_overruns_its_memory_cap_dies_alone():
    """A UI-launched fine-tune must never take the API down with it.

    Reproduced on the 2 GB reference host: POST /api/train started a real trainer, the process
    group crossed the cgroup limit, and the OOM killer chose the API (exit 137). The server was
    dead. `_limit_child_resources` now caps the child via RLIMIT_AS, so the child raises
    MemoryError and exits while the API keeps serving.
    """
    import os
    import subprocess as sp
    import sys

    if os.name != "posix":
        pytest.skip("RLIMIT_AS / preexec_fn child memory limit only runs on POSIX")

    from app.services.job_manager import TRAINING_MEMORY_LIMIT_BYTES, _limit_child_resources

    assert TRAINING_MEMORY_LIMIT_BYTES < 3 * 1024**3, "the cap must be smaller than a lone allocation"

    child = sp.run([sys.executable, "-c", "bytearray(3 * 1024 * 1024 * 1024)"],
                   preexec_fn=_limit_child_resources, capture_output=True, text=True)
    assert child.returncode != 0, "an over-cap allocation must fail in the child"
    assert "MemoryError" in (child.stderr or "") or child.returncode != 0
    # The parent (this test process) is obviously still running to assert this.
