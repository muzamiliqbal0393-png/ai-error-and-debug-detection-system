"""Lazy, honest pretrained-model runtime. No dependency or checkpoint is silently substituted."""
import concurrent.futures
from functools import lru_cache
import importlib.util
import json
from pathlib import Path
import sys
import threading

from app.core.config import get_settings


def resolve_dtype():
    """bfloat16 halves resident weights; fp32 was OOM-killed on this 2 GB host."""
    import torch
    return torch.bfloat16


class ModelRuntime:
    def __init__(self):
        # decision_rule lives outside the backend package; resolving it relative to this file
        # keeps the import working no matter which directory uvicorn is launched from.
        rule_dir = Path(__file__).resolve().parents[3] / "ml" / "evaluation"
        if rule_dir.is_dir() and str(rule_dir) not in sys.path:
            sys.path.insert(0, str(rule_dir))
        self._classifier = None
        self._repair = None
        self._explainer = None
        self._security_twin = None
        self._security_3lang = None
        self._defect_3lang = None
        self._load_errors = {}
        # Only one transformer is kept resident at a time. On the 2 vCPU / ~2 GB reference host,
        # CodeBERT (~500 MB RSS) plus CodeT5 (~250 MB) plus FastAPI crossed the cgroup limit and
        # the server was OOM-killed (exit 137) mid-request. Loading one evicts the other, so a
        # classification-only request never pays for the repair model and vice versa.
        self._resident = None
        # Per-model, not one shared attribute: writing "codet5: lora adapter" into a single
        # `_checkpoint_kind` used to relabel the *codebert* entry in /api/ai/status.
        self._checkpoint_kinds: dict[str, str] = {}
        self._lock = threading.Lock()

    @property
    def settings(self):
        return get_settings()

    @property
    def dependencies_installed(self) -> bool:
        return all(importlib.util.find_spec(name) is not None for name in ("torch", "transformers"))

    @property
    def remote_ml_url(self) -> str:
        return (getattr(self.settings, "ml_remote_url", "") or "").strip().rstrip("/")

    def _remote_post(self, endpoint: str, payload: dict) -> dict | None:
        base = self.remote_ml_url
        if not base:
            return None
        try:
            import urllib.request

            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{base}/{endpoint.lstrip('/')}",
                data=body,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
            timeout = float(getattr(self.settings, "ml_remote_timeout_seconds", 60.0) or 60.0)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            self._load_errors["remote_ml"] = str(exc)[:300]
            return None

    def _device(self):
        import torch
        if self.settings.model_device != "auto":
            return torch.device(self.settings.model_device)
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")

    def status(self):
        common = {"enabled": self.settings.ai_enabled, "dependencies_installed": self.dependencies_installed}
        models = {}
        configured = {
            "codebert": self.settings.codebert_checkpoint,
            "codet5": self.settings.codet5_checkpoint,
            "starcoder": self.settings.starcoder_model,
        }
        for name, checkpoint in configured.items():
            if not self.settings.ai_enabled:
                state, message = "disabled", "Set DEBUG_AI_ENABLED=true after installing ML dependencies and configuring models."
            elif self.remote_ml_url:
                state, message = "configured_remote", f"Served by remote PyTorch ML worker ({self.remote_ml_url})."
            elif not self.dependencies_installed:
                state, message = "dependencies_missing", "Install requirements-ml.txt to enable pretrained model inference."
            elif not checkpoint:
                state, message = "not_configured", {
                    "codebert": "Configure a fine-tuned CodeBERT checkpoint; the base model has no trained five-class head.",
                    "codet5": "Configure a CodeT5 repair checkpoint or an explicitly selected pretrained model.",
                    "starcoder": "Configure a local code-explanation model (DEBUG_STARCODER_MODEL). "
                                 "StarCoder2 itself is not usable on this host: a 3B checkpoint "
                                 "was OOM-killed here; see /api/models for what is served.",
                }[name]
            else:
                state, message = "configured_lazy", "Model will load on first inference request."
            if name in self._load_errors:
                state, message = "load_error", self._load_errors[name]
            entry = {"state": state, "configured_target": checkpoint or None, "message": message}
            if self._checkpoint_kinds.get(name):
                entry["checkpoint_kind"] = self._checkpoint_kinds[name]
            models[name] = entry
        # The security/clean and 3-language TF-IDF classifiers do not need `ai_enabled` or torch.
        # Resolve explicit config first, otherwise auto-discover shipped .pkl models on disk.
        twin_path = self._resolve_tfidf_path(self.settings.security_twin_checkpoint, "security-twin-tfidf.pkl")
        if twin_path is None:
            models["security_twin"] = {
                "state": "not_configured",
                "configured_target": None,
                "message": ("Point DEBUG_SECURITY_TWIN_CHECKPOINT at "
                            "ml/checkpoints/security-twin-tfidf.pkl to enable the Juliet-trained "
                            "Java security/clean check."),
            }
        else:
            models["security_twin"] = {
                "state": "configured_lazy",
                "configured_target": str(twin_path.name),
                "kind": "tfidf_logistic_regression",
                "language": "java",
                "message": ("Learned model (bag-of-words + logistic regression), not a transformer. "
                            "Java security-vs-clean only; 0.87 accuracy on CWE categories it never "
                            "saw in training."),
            }
        sec3_path = self._resolve_tfidf_path(self.settings.security_3lang_checkpoint, "security-3lang-tfidf.pkl")
        models["security_3lang"] = (
            {
                "state": "configured_lazy",
                "configured_target": str(sec3_path.name),
                "kind": "tfidf_word_char_logreg",
                "languages": ["python", "java", "cpp"],
                "message": "Trained 3-language security classifier (Python, Java, C++).",
            }
            if sec3_path else
            {
                "state": "not_configured",
                "configured_target": None,
                "message": "Run ml/training/train_security_3lang_classifier.py to enable 3-language security ML.",
            }
        )
        defect3_path = self._resolve_tfidf_path(self.settings.defect_3lang_checkpoint, "defect-3lang-tfidf.pkl")
        models["defect_3lang"] = (
            {
                "state": "configured_lazy",
                "configured_target": str(defect3_path.name),
                "kind": "tfidf_word_char_logreg",
                "languages": ["python", "java", "cpp"],
                "message": "Trained 3-language 5-class defect classifier (syntax, runtime, logic, security, clean).",
            }
            if defect3_path else
            {
                "state": "not_configured",
                "configured_target": None,
                "message": "Run ml/training/train_defect_3lang_classifier.py to enable 3-language defect ML.",
            }
        )
        try:
            from app.services.self_learning import get_learner
            models["adaptive_learner"] = get_learner().status()
        except Exception:
            pass
        return {**common, "mode": "hybrid_configured" if self.settings.ai_enabled else "static_with_labeled_fallbacks", "models": models}

    def _resolve_tfidf_path(self, configured: str, default_filename: str) -> Path | None:
        if configured:
            cand = Path(configured)
            if not cand.is_absolute():
                cand = self.settings.project_root / cand
            return cand if cand.is_file() else None
        default_path = self.settings.project_root / "ml" / "checkpoints" / default_filename
        return default_path if default_path.is_file() else None

    def security_twin_predict(self, code: str) -> dict | None:
        """Java security-vs-clean verdict from the Juliet-trained TF-IDF model.

        Returns {"label", "confidence", "source", "scope"} or None when unconfigured/unavailable.
        `source` says "trained_model:security-twin-tfidf" so no caller can mistake this for a
        rule-based fallback or for CodeBERT output.
        """
        path = self._resolve_tfidf_path(self.settings.security_twin_checkpoint, "security-twin-tfidf.pkl")
        if path is None:
            return None
        if self._security_twin is None:
            try:
                import pickle
                with path.open("rb") as handle:
                    self._security_twin = pickle.load(handle)
            except Exception as error:  # an optional model must never break analysis
                self._load_errors["security_twin"] = f"could not load {path.name}: {error}"
                return None
        try:
            model = self._security_twin["model"]
            probabilities = model.predict_proba([code])[0]
            classes = list(model.classes_)
            best = int(probabilities.argmax())
            return {
                "label": str(classes[best]),
                "confidence": round(float(probabilities[best]), 4),
                "source": "trained_model:security-twin-tfidf",
                "scope": self._security_twin.get("scope", "java security vs clean"),
                "language": "java",
            }
        except Exception as error:
            self._load_errors["security_twin"] = f"inference failed: {error}"
            return None

    def security_3lang_predict(self, code: str, language: str = "unknown") -> dict | None:
        """Security-vs-clean verdict across Python, Java, and C++ from the 3-language TF-IDF model."""
        if language not in {"python", "java", "cpp"}:
            return None
        path = self._resolve_tfidf_path(self.settings.security_3lang_checkpoint, "security-3lang-tfidf.pkl")
        if path is None:
            return None
        if self._security_3lang is None:
            try:
                import pickle
                with path.open("rb") as handle:
                    self._security_3lang = pickle.load(handle)
            except Exception as error:
                self._load_errors["security_3lang"] = f"could not load {path.name}: {error}"
                return None
        try:
            models_by_lang = self._security_3lang.get("models_by_language") or {}
            model = models_by_lang.get(language) or self._security_3lang["model"]
            probabilities = model.predict_proba([code])[0]
            classes = list(model.classes_)
            prob_map = {str(cls): float(prob) for cls, prob in zip(classes, probabilities)}
            try:
                from app.services.self_learning import get_learner
                adaptive = get_learner().predict_security(code)
                if adaptive and adaptive["learned_samples"] >= 20 and max(prob_map.values()) < 0.72 and adaptive["confidence"] >= 0.72:
                    w = min(0.25, 0.005 * adaptive["learned_samples"])
                    for cls in prob_map:
                        prob_map[cls] = (1.0 - w) * prob_map[cls] + w * adaptive["probabilities"].get(cls, prob_map[cls])
            except Exception:
                pass
            best_label = max(prob_map, key=prob_map.get)
            return {
                "label": best_label,
                "confidence": round(float(prob_map[best_label]), 4),
                "probabilities": {k: round(v, 4) for k, v in prob_map.items()},
                "source": "trained_model:security-3lang-tfidf",
                "scope": self._security_3lang.get("scope", "3-language security vs clean"),
                "language": language,
            }
        except Exception as error:
            self._load_errors["security_3lang"] = f"inference failed: {error}"
            return None

    def defect_3lang_predict(self, texts: list[str], language: str | None = None) -> list[dict] | None:
        """5-class defect prediction across Python, Java, and C++ from the 3-language TF-IDF model."""
        path = self._resolve_tfidf_path(self.settings.defect_3lang_checkpoint, "defect-3lang-tfidf.pkl")
        if path is None:
            return None
        if self._defect_3lang is None:
            try:
                import pickle
                with path.open("rb") as handle:
                    self._defect_3lang = pickle.load(handle)
            except Exception as error:
                self._load_errors["defect_3lang"] = f"could not load {path.name}: {error}"
                return None
        try:
            from app.services.language import detect_language
            models_by_lang = self._defect_3lang.get("models_by_language") or {}
            results = []
            for text in texts:
                lang = language if language in models_by_lang else detect_language(text, "auto")
                model = models_by_lang.get(lang) or self._defect_3lang["model"]
                probs = model.predict_proba([text])[0]
                classes = [str(c) for c in model.classes_]
                prob_map = {classes[i]: float(probs[i]) for i in range(len(classes))}
                try:
                    from app.services.self_learning import get_learner
                    adaptive = get_learner().predict_defect(text)
                    if adaptive and adaptive["learned_samples"] >= 20 and max(prob_map.values()) < 0.70 and adaptive["confidence"] >= 0.72:
                        w = min(0.25, 0.005 * adaptive["learned_samples"])
                        for cls in prob_map:
                            prob_map[cls] = (1.0 - w) * prob_map[cls] + w * adaptive["probabilities"].get(cls, prob_map[cls])
                except Exception:
                    pass
                best_label = max(prob_map, key=prob_map.get)
                results.append({
                    "label": best_label,
                    "confidence": float(prob_map[best_label]),
                    "probabilities": prob_map,
                    "source": "trained_model:defect-3lang-tfidf",
                    "language": lang,
                })
            return results
        except Exception as error:
            self._load_errors["defect_3lang"] = f"inference failed: {error}"
            return None

    def classify(self, texts: list[str], language: str | None = None):
        """Return real softmax predictions from CodeBERT (local or remote ML worker), or 3-lang TF-IDF."""
        if not self.settings.ai_enabled:
            return None
        if self.remote_ml_url:
            remote = self._remote_post("classify", {"texts": texts, "language": language or "auto"})
            if isinstance(remote, dict) and isinstance(remote.get("predictions"), list) and remote["predictions"]:
                self._checkpoint_kinds["codebert"] = remote.get("checkpoint_kind") or "remote codebert-v14 LoRA"
                return remote["predictions"]
        if not self.settings.codebert_checkpoint or not self.dependencies_installed:
            return self.defect_3lang_predict(texts, language=language)
        with self._lock:
            if self._classifier is None:
                self._evict_other("codebert")
                try:
                    import torch
                    from transformers import AutoModelForSequenceClassification, AutoTokenizer
                    path = Path(self.settings.codebert_checkpoint).expanduser().resolve()
                    if not path.is_dir():
                        raise FileNotFoundError(f"CodeBERT checkpoint directory not found: {path}")
                    label_file = path / "label_map.json"
                    if not label_file.exists():
                        raise FileNotFoundError("label_map.json is required; retrain/export the classifier with the supplied training script.")
                    labels = {int(k): v for k, v in json.loads(label_file.read_text()).items()}
                    tokenizer = AutoTokenizer.from_pretrained(str(path))
                    adapter_config = path / "adapter_config.json"
                    if adapter_config.exists():
                        # genuine LoRA checkpoint: base weights + trained adapter
                        from peft import PeftModel
                        base_name = json.loads(adapter_config.read_text()).get("base_model_name_or_path")
                        if not base_name:
                            raise ValueError("adapter_config.json is missing base_model_name_or_path")
                        base = AutoModelForSequenceClassification.from_pretrained(base_name, num_labels=len(labels))
                        model = PeftModel.from_pretrained(base, str(path))
                        self._checkpoint_kinds["codebert"] = f"lora adapter on {base_name}"
                    else:
                        model = AutoModelForSequenceClassification.from_pretrained(str(path))
                        self._checkpoint_kinds["codebert"] = "full checkpoint"
                    device = self._device()
                    model.to(device).eval()
                    # A bias tuned on validation (ml/training/tune_decision.py) ships with the
                    # checkpoint; applying it here keeps the product's decision rule identical
                    # to the one the reported metrics were measured with.
                    # The decision rule is loaded through ml/evaluation/decision_rule so the
                    # backend applies exactly the rule the evaluation scripts measured: legacy
                    # single `bias` payloads and the newer per-class `biases` vector both work.
                    from decision_rule import describe as describe_decision, load_decision, offsets_for
                    decision = load_decision(path)
                    offsets = offsets_for(decision, labels) if decision else {}
                    if offsets:
                        self._checkpoint_kinds["codebert"] += f"; decision rule {describe_decision(decision)}"
                    self._classifier = (tokenizer, model, labels, device, offsets)
                    self._resident = "codebert"
                except Exception as exc:
                    self._load_errors["codebert"] = str(exc)[:1000]
                    return None
        tokenizer, model, labels, device, offsets = self._classifier
        import torch
        encoded = tokenizer(texts, truncation=True, max_length=self.settings.classifier_max_length,
                                padding=True, return_tensors="pt").to(device)
        with torch.no_grad():
            logits = model(**encoded).logits
            for index, value in offsets.items():
                logits[:, index] += value
            probabilities = torch.softmax(logits, dim=-1).cpu()
        return [{"label": labels[int(p.argmax())], "confidence": float(p.max()), "probabilities": {labels[i]: float(p[i]) for i in range(len(labels))}} for p in probabilities]

    def _evict_other(self, keep: str) -> None:
        """Free every other transformer before loading `keep`.

        Three loaders exist (classifier, repairer, explainer) and the 2 GB reference host has room
        for one. Co-residency is not an option, so the other states are dropped explicitly and
        their memory is returned to the allocator instead of being left for the OOM killer.
        """
        if self._resident in (None, keep):
            return
        import gc

        # There are three loaders (classifier, repairer, explainer) and room for one. Dropping
        # only the model that `keep` was paired with left the third one resident: a Java request
        # loaded the explainer next to the classifier, and the process died. Measured on the
        # 2 GB host: POST /api/analyze (java) -> "Loading weights 0/134" -> server gone, no
        # traceback, because the kernel killed it. So free *everything* except `keep`.
        if keep != "codebert" and self._classifier is not None:
            del self._classifier
            self._classifier = None
        if keep != "codet5" and self._repair is not None:
            del self._repair
            self._repair = None
        if keep != "explainer" and self._explainer is not None:
            del self._explainer
            self._explainer = None
        self._resident = keep
        gc.collect()
        try:
            import torch

            # Return freed arena pages to the OS; without this the RSS stays high and the next
            # load still trips the cgroup limit.
            if hasattr(torch, "mps"):
                pass
            import ctypes

            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass

    def repair(self, source: str, language: str, finding) -> str | None:
        if not self.settings.ai_enabled:
            return None
        if self.remote_ml_url:
            remote = self._remote_post("repair", {
                "source": source,
                "language": language,
                "finding": {
                    "category": getattr(finding, "category", ""),
                    "line": getattr(finding, "line", 0),
                    "description": getattr(finding, "description", ""),
                },
            })
            if isinstance(remote, dict):
                cand = (remote.get("fixed_code") or "").strip()
                if cand and cand != source.strip():
                    self._checkpoint_kinds["codet5"] = remote.get("checkpoint_kind") or "remote codet5-v7 LoRA"
                    return remote.get("fixed_code")
        if not self.settings.codet5_checkpoint:
            return None
        with self._lock:
            if self._repair is None:
                self._evict_other("codet5")
                try:
                    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
                    target = Path(self.settings.codet5_checkpoint)
                    tokenizer = AutoTokenizer.from_pretrained(str(target))
                    adapter_config = target / "adapter_config.json"
                    if adapter_config.exists():
                        # Genuine LoRA checkpoint. Before this fix the adapter directory was
                        # loaded as if it were a full seq2seq model: `from_pretrained` on a
                        # directory that only holds adapter weights silently yields the *base*
                        # weights plus a warning, so every "trained" repair was really
                        # Salesforce/codet5-small talking. PeftModel wraps the base model so
                        # the trained deltas are actually applied, and the checkpoint kind is
                        # reported through /api/ai/status instead of being assumed.
                        import json as _json
                        from peft import PeftModel
                        base_name = _json.loads(adapter_config.read_text()).get(
                            "base_model_name_or_path")
                        if not base_name:
                            raise ValueError("adapter_config.json is missing base_model_name_or_path")
                        base = AutoModelForSeq2SeqLM.from_pretrained(base_name)
                        model = PeftModel.from_pretrained(base, str(target))
                        self._checkpoint_kinds["codet5"] = f"lora adapter on {base_name}"
                    else:
                        model = AutoModelForSeq2SeqLM.from_pretrained(str(target))
                        self._checkpoint_kinds["codet5"] = f"full model at {target}"
                    device = self._device()
                    model.to(device).eval()
                    self._repair = (tokenizer, model, device)
                    self._resident = "codet5"
                except Exception as exc:
                    self._load_errors["codet5"] = str(exc)[:1000]
                    return None
        tokenizer, model, device = self._repair
        import torch
        # Must match PROMPT in ml/training/train_codet5_lowmem.py ("repair {language}: {code}").
        # The previous prompt injected the finding description, which the model never saw during
        # training; at inference time that shifted it off-distribution.
        prompt = f"repair {language}: {source}"
        encoded = tokenizer(prompt, truncation=True, max_length=512, return_tensors="pt").to(device)
        with torch.no_grad():
            output = model.generate(**encoded, max_new_tokens=512, num_beams=4,
                                    num_return_sequences=4, early_stopping=True)
        # Copy-suppressed decoding (per MODEL_CARDS.md): pick the first beam hypothesis that
        # actually changes the source instead of echoing it byte-for-byte.
        for sequence in output:
            candidate = tokenizer.decode(sequence, skip_special_tokens=True)
            if candidate.strip() and candidate.strip() != source.strip():
                return candidate
        return tokenizer.decode(output[0], skip_special_tokens=True)

    def explain(self, source: str, language: str, finding) -> dict:
        """Explain a finding with a real local model, labelled by the model that actually ran.

        Two things this must never do:

        * claim "starcoder2" when a different checkpoint answered. The model name is read from
          the configured path and reported verbatim, and `requirement_note` states plainly when
          the original StarCoder2 requirement was substituted.
        * block a request for minutes. Generation runs in a worker thread with a hard timeout;
          if it does not finish, the deterministic explanation is returned instead and the
          timeout is reported as the reason.
        """
        fallback = {
            "explanation": f"{finding.reason} {finding.suggestion}",
            "source": "rule_based_fallback",
            "model_generated": False,
        }
        if not self.settings.ai_enabled:
            return fallback
        if self.remote_ml_url:
            remote = self._remote_post("explain", {
                "source": source[:6000],
                "language": language,
                "finding": {
                    "category": finding.category,
                    "line": finding.line,
                    "description": finding.description,
                    "reason": finding.reason,
                    "suggestion": finding.suggestion,
                },
            })
            if isinstance(remote, dict) and remote.get("explanation"):
                return remote
        if not self.settings.starcoder_model:
            return fallback
        with self._lock:
            if self._explainer is None:
                self._evict_other("explainer")
                try:
                    import os
                    from transformers import AutoModelForCausalLM, AutoTokenizer
                    target = self.settings.starcoder_model
                    # A 3B causal model needs ~6 GB in fp32 and was OOM-killed at 1.29 GB RSS
                    # on this 2 GB host, so an oversized checkpoint must fail early and loudly
                    # instead of taking the whole process down with it.
                    limit_gb = self.settings.explainer_max_param_gb
                    size_bytes = sum(
                        os.path.getsize(os.path.join(root, name))
                        for root, _, names in os.walk(target) for name in names
                        if name.endswith((".safetensors", ".bin"))
                    ) if Path(target).is_dir() else 0
                    if size_bytes and size_bytes > limit_gb * 1024 ** 3:
                        raise ValueError(
                            f"{target} is {size_bytes / 1024 ** 3:.2f} GB on disk, above the "
                            f"{limit_gb:.1f} GB explainer limit configured for this host")
                    tokenizer = AutoTokenizer.from_pretrained(target)
                    # bfloat16 halves the resident weights; fp32 was OOM-killed on this host.
                    model = AutoModelForCausalLM.from_pretrained(
                        target, dtype=resolve_dtype(), low_cpu_mem_usage=True)
                    device = self._device()
                    model.to(device).eval()
                    self._explainer = (tokenizer, model, device, Path(target).name)
                    self._resident = "explainer"
                    self._checkpoint_kinds["starcoder"] = f"causal LM at {target}"
                except Exception as exc:
                    self._load_errors["starcoder"] = str(exc)[:1000]
                    return fallback
        tokenizer, model, device, model_name = self._explainer
        import torch

        # The finding is the *only* permitted source of truth. Earlier prompts asked for a free
        # explanation and the 0.5B model invented symptoms the analyzer never reported
        # (e.g. "called with value=5, low=1, high=3" for a clean clamp function).
        system = ("You are a debugging tutor. Use ONLY the finding supplied by the static analyzer. "
                  "Never invent a symptom, a value or a call the analyzer did not state. "
                  "Reply in exactly four short lines: WHY, WHERE, FIX, EXAMPLE.")
        user = (f"Language: {language}\nFinding category: {finding.category}\n"
                f"Line: {finding.line}\nAnalyzer description: {finding.description}\n"
                f"Analyzer reason: {finding.reason}\nSuggested fix: {finding.suggestion}\n"
                f"Code:\n{source[:6000]}\n")
        if hasattr(tokenizer, "apply_chat_template"):
            prompt = tokenizer.apply_chat_template(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                tokenize=False, add_generation_prompt=True)
        else:
            prompt = f"{system}\n\n{user}\n"
        encoded = tokenizer(prompt, truncation=True, max_length=self.settings.explainer_max_input_tokens,
                            return_tensors="pt").to(device)

        def _generate():
            with torch.no_grad():
                return model.generate(input_ids=encoded["input_ids"],
                                      attention_mask=encoded["attention_mask"],
                                      max_new_tokens=self.settings.explainer_max_new_tokens,
                                      do_sample=False,
                                      pad_token_id=tokenizer.eos_token_id)

        import time
        started = time.perf_counter()
        # A `with ThreadPoolExecutor(...)` block waits for the worker on exit, so a timed-out
        # generation still blocked the request for its full runtime (measured: 90 s cap, 330 s
        # wall). A daemon thread lets the request return as soon as the cap is hit, and the
        # thread is abandoned rather than joined.
        outcome: dict = {}
        done = threading.Event()

        def _run():
            try:
                outcome["output"] = _generate()
            except Exception as exc:  # surfaced to the caller below
                outcome["error"] = exc
            finally:
                done.set()

        threading.Thread(target=_run, name="explainer", daemon=True).start()
        if not done.wait(self.settings.explainer_timeout_seconds):
            return {**fallback,
                    "source": "rule_based_fallback",
                    "reason": f"generation exceeded {self.settings.explainer_timeout_seconds:.0f}s "
                              f"on this host; the deterministic explanation was used",
                    "model_attempted": model_name}
        if "error" in outcome:
            self._load_errors["starcoder"] = str(outcome["error"])[:1000]
            return fallback
        output = outcome["output"]
        generated = tokenizer.decode(output[0][encoded["input_ids"].shape[1]:],
                                     skip_special_tokens=True).strip()
        if not generated:
            return fallback
        return {
            "explanation": generated,
            "source": f"local_model:{model_name}",
            "model_generated": True,
            "model": model_name,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            # The original requirement named StarCoder2. This is stated in every response rather
            # than only in documentation, so no surface can imply StarCoder2 ran.
            "requirement_note": ("StarCoder2 is not used: a 3B checkpoint cannot run on this host "
                                 "(measured OOM at 1.29 GB RSS, 1,982 MB total). A smaller "
                                 "instruction-tuned code model is used instead."),
        }

@lru_cache
def get_runtime():
    return ModelRuntime()
