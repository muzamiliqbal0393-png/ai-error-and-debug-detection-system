

def test_only_one_model_state_survives_whichever_is_loaded():
    """Three loaders, room for one, and the eviction must be exhaustive.

    Reproduced on the 2 GB reference host: the explainer was loaded without evicting the
    classifier, the process went over the cgroup limit, and `POST /api/analyze` on a Java file
    returned nothing at all -- the server was simply gone, with no traceback. The original
    `_evict_other` only dropped the counterpart of `keep`, so a third resident model was possible.
    """
    from app.services.ai_runtime import ModelRuntime

    runtime = ModelRuntime()
    # Stand-ins: the eviction logic must not care what the loaded object actually is.
    runtime._classifier = ("tok", "model", ["a"], "cpu", {})
    runtime._repair = ("tok", "model", "cpu")
    runtime._explainer = ("tok", "model", "cpu", "starcoder")

    for keep, kept, dropped in [
        ("codebert", "_classifier", ("_repair", "_explainer")),
        ("codet5", "_repair", ("_classifier", "_explainer")),
        ("explainer", "_explainer", ("_classifier", "_repair")),
    ]:
        runtime._resident = "something-else"
        runtime._classifier = runtime._repair = runtime._explainer = ("tok", "model", "cpu", {})
        runtime._evict_other(keep)
        assert getattr(runtime, kept) is not None, f"{keep} must survive its own load"
        for name in dropped:
            assert getattr(runtime, name) is None, (
                f"loading {keep} left {name} resident; that is the configuration that OOM-killed "
                f"the server")
        assert runtime._resident == keep
