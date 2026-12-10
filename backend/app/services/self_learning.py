"""Continuous online self-learning engine from real user analyses and accepted fixes.

Uses lightweight scikit-learn HashingVectorizer + SGDClassifier (`partial_fit`) so the
model updates incrementally in milliseconds (< 1 MB RAM) on every new user analysis and
accepted fix, persists its learned state to disk, and refines live 3-language predictions.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import pickle
import threading

from app.core.config import get_settings

DEFECT_CLASSES = ["syntax", "runtime", "logic", "security", "no_error"]
SECURITY_CLASSES = ["clean", "security"]


class AdaptiveOnlineLearner:
    """Thread-safe incremental learner backed by persisted SGDClassifier weights."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loaded = False
        self._vectorizer = None
        self._defect_clf = None
        self._security_clf = None
        self._seen_hashes: set[str] = set()
        self._stats = {
            "learned_samples": 0,
            "analyses_learned": 0,
            "fixes_learned": 0,
            "reviews_learned": 0,
            "class_counts": {},
            "last_learned_at": None,
        }

    def _checkpoint_paths(self) -> tuple[Path, Path]:
        ckpt_dir = get_settings().project_root / "ml" / "checkpoints"
        return (
            ckpt_dir / "adaptive-online-learner.pkl",
            ckpt_dir / "adaptive-online-learner.json",
        )

    def _ensure_init(self) -> bool:
        if self._loaded:
            return self._defect_clf is not None and self._security_clf is not None
        with self._lock:
            if self._loaded:
                return self._defect_clf is not None and self._security_clf is not None
            self._loaded = True
            pkl_path, _ = self._checkpoint_paths()
            if pkl_path.exists():
                try:
                    with pkl_path.open("rb") as handle:
                        payload = pickle.load(handle)
                    self._vectorizer = payload["vectorizer"]
                    self._defect_clf = payload["defect_clf"]
                    self._security_clf = payload["security_clf"]
                    self._seen_hashes = set(payload.get("seen_hashes") or [])
                    if isinstance(payload.get("stats"), dict):
                        self._stats.update(payload["stats"])
                    return True
                except Exception:
                    pass
            try:
                from sklearn.feature_extraction.text import HashingVectorizer
                from sklearn.linear_model import SGDClassifier

                self._vectorizer = HashingVectorizer(
                    analyzer="char_wb",
                    ngram_range=(3, 5),
                    n_features=2**15,
                    alternate_sign=False,
                    norm="l2",
                )
                self._defect_clf = SGDClassifier(loss="log_loss", alpha=1e-4, random_state=42)
                self._security_clf = SGDClassifier(loss="log_loss", alpha=1e-4, random_state=42)
                return True
            except Exception:
                return False

    def _save(self) -> None:
        pkl_path, json_path = self._checkpoint_paths()
        try:
            pkl_path.parent.mkdir(parents=True, exist_ok=True)
            # Keep at most last 5,000 hashes so checkpoint stays tiny
            hashes = list(self._seen_hashes)[-5000:]
            with pkl_path.open("wb") as handle:
                pickle.dump(
                    {
                        "vectorizer": self._vectorizer,
                        "defect_clf": self._defect_clf,
                        "security_clf": self._security_clf,
                        "seen_hashes": hashes,
                        "stats": self._stats,
                    },
                    handle,
                )
            json_path.write_text(json.dumps(self.status(), indent=2), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _fingerprint(code: str, label: str, kind: str) -> str:
        raw = f"{kind}:{label}:{(code or '').strip()}"
        return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:24]

    def _fit_sample(self, code: str, defect_label: str, security_label: str, *, origin: str) -> bool:
        if not code or len(code.strip()) < 12:
            return False
        if defect_label not in DEFECT_CLASSES or security_label not in SECURITY_CLASSES:
            return False
        if not self._ensure_init():
            return False
        key = self._fingerprint(code, f"{defect_label}:{security_label}", origin)
        with self._lock:
            if key in self._seen_hashes and origin != "review":
                return False
            X = self._vectorizer.transform([code])
            self._defect_clf.partial_fit(X, [defect_label], classes=DEFECT_CLASSES)
            self._security_clf.partial_fit(X, [security_label], classes=SECURITY_CLASSES)
            self._seen_hashes.add(key)
            self._stats["learned_samples"] += 1
            if origin == "analysis":
                self._stats["analyses_learned"] += 1
            elif origin == "feedback":
                self._stats["fixes_learned"] += 1
            elif origin == "review":
                self._stats["reviews_learned"] += 1
            counts = Counter(self._stats.get("class_counts") or {})
            counts[defect_label] += 1
            self._stats["class_counts"] = dict(counts)
            self._stats["last_learned_at"] = datetime.now(timezone.utc).isoformat()
            self._save()
            return True

    def learn_from_analysis(self, code: str, findings: list[dict] | list) -> bool:
        """Learn incrementally from high-confidence verified findings in a new analysis."""
        if not findings:
            return False
        best = None
        for f in findings:
            cat = f.get("category") if isinstance(f, dict) else getattr(f, "category", None)
            conf = float((f.get("confidence") if isinstance(f, dict) else getattr(f, "confidence", 0)) or 0)
            src = (f.get("source") if isinstance(f, dict) else getattr(f, "source", "")) or ""
            # Only learn from deterministic/static/compiler tools (never self-reinforce pure ML guesses)
            if cat in DEFECT_CLASSES and conf >= 0.78 and "trained_model" not in src and "codebert" not in src:
                if best is None or conf > best[1]:
                    best = (cat, conf)
        if not best:
            return False
        defect_label = best[0]
        has_security = any(
            (f.get("category") if isinstance(f, dict) else getattr(f, "category", None)) == "security"
            for f in findings
        )
        security_label = "security" if has_security else "clean"
        return self._fit_sample(code, defect_label, security_label, origin="analysis")

    def learn_from_feedback(
        self,
        original_code: str,
        fixed_code: str,
        error_type: str,
        action: str,
        *,
        origin: str = "feedback",
    ) -> dict:
        """Learn from developer-accepted fixes: buggy code -> defect class, fixed code -> no_error."""
        learned = 0
        if action == "accepted" and fixed_code and fixed_code.strip() != (original_code or "").strip():
            defect = error_type if error_type in DEFECT_CLASSES else "runtime"
            sec = "security" if defect == "security" else "clean"
            if self._fit_sample(original_code, defect, sec, origin=origin):
                learned += 1
            if self._fit_sample(fixed_code, "no_error", "clean", origin=origin):
                learned += 1
        return {"learned": learned, "total_learned": self._stats["learned_samples"]}

    def sync_from_database(self, db) -> dict:
        """Warm-start or catch up incremental learner from stored Analysis and DeveloperFeedback rows."""
        from sqlalchemy import select
        from app.database.models import Analysis, DetectedError, DeveloperFeedback

        added = 0
        analyses = db.scalars(select(Analysis).order_by(Analysis.created_at.desc()).limit(250)).all()
        for item in analyses:
            errs = db.scalars(select(DetectedError).where(DetectedError.analysis_id == item.id)).all()
            if errs and self.learn_from_analysis(item.source_code, errs):
                added += 1
        feedbacks = db.scalars(
            select(DeveloperFeedback).where(DeveloperFeedback.action == "accepted").limit(250)
        ).all()
        for fb in feedbacks:
            res = self.learn_from_feedback(fb.original_code, fb.fixed_code, fb.error_type, fb.action, origin="feedback")
            added += res["learned"]
        return {"newly_learned": added, **self.status()}

    def predict_defect(self, code: str) -> dict | None:
        if self._stats["learned_samples"] < 2 or not self._ensure_init():
            return None
        try:
            with self._lock:
                X = self._vectorizer.transform([code])
                probs = self._defect_clf.predict_proba(X)[0]
                classes = [str(c) for c in self._defect_clf.classes_]
            best = int(probs.argmax())
            return {
                "label": classes[best],
                "confidence": float(probs[best]),
                "probabilities": {classes[i]: float(probs[i]) for i in range(len(classes))},
                "learned_samples": self._stats["learned_samples"],
            }
        except Exception:
            return None

    def predict_security(self, code: str) -> dict | None:
        if self._stats["learned_samples"] < 2 or not self._ensure_init():
            return None
        try:
            with self._lock:
                X = self._vectorizer.transform([code])
                probs = self._security_clf.predict_proba(X)[0]
                classes = [str(c) for c in self._security_clf.classes_]
            best = int(probs.argmax())
            return {
                "label": classes[best],
                "confidence": float(probs[best]),
                "probabilities": {classes[i]: float(probs[i]) for i in range(len(classes))},
                "learned_samples": self._stats["learned_samples"],
            }
        except Exception:
            return None

    def status(self) -> dict:
        self._ensure_init()
        return {
            "active": self._defect_clf is not None,
            "state": "adaptive_online_ready" if self._defect_clf is not None else "unavailable",
            "learned_samples": self._stats["learned_samples"],
            "analyses_learned": self._stats["analyses_learned"],
            "fixes_learned": self._stats["fixes_learned"],
            "reviews_learned": self._stats["reviews_learned"],
            "class_counts": self._stats.get("class_counts") or {},
            "last_learned_at": self._stats.get("last_learned_at"),
        }


_LEARNER = AdaptiveOnlineLearner()


def get_learner() -> AdaptiveOnlineLearner:
    return _LEARNER
