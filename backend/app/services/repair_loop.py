"""Bounded automatic repair loop with honest per-iteration evidence.

Workflow (each step real, nothing simulated):
  1. analyze the current source with the hybrid engine;
  2. pick the highest-value finding that has a *genuine* available correction
     (deterministic compiler/AST-backed patch, or a trained CodeT5 checkpoint);
  3. apply the correction, re-analyze, and record whether the finding disappeared
     without introducing new findings;
  4. repeat up to ``max_iterations``.

A finding is never reported as "repaired" unless re-analysis confirms it is gone.
When no trustworthy correction exists the loop returns a manual suggestion instead.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import ast

from app.core.config import get_settings
from app.services.deterministic_fixes import deterministic_fix
from app.services.hybrid_engine import HybridDetectionEngine

SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}


@dataclass
class Iteration:
    iteration: int
    finding_id: str
    description: str
    category: str
    severity: str
    line: int
    fix_source: str
    applied: bool
    resolved: bool
    new_findings: int
    code_before: str
    code_after: str


@dataclass
class RepairLoopResult:
    initial_findings: int
    final_findings: int
    resolved_findings: int
    iterations: list[Iteration] = field(default_factory=list)
    code: str = ""
    remaining: list[dict] = field(default_factory=list)
    manual_suggestions: list[dict] = field(default_factory=list)
    models_used: list[str] = field(default_factory=list)
    status: str = "completed"


def _finding_key(finding: dict) -> tuple:
    """Line-insensitive identity: a patch that inserts lines must not look like a new defect."""
    description = (finding.get("description") or "").strip().lower()[:80]
    return (finding.get("category"), description)


def _codebert_repair(source: str, language: str, explanation: str | None = None) -> str | None:
    """Use the trained CodeT5 checkpoint when one is genuinely configured."""
    from app.services.ai_runtime import get_runtime

    runtime = get_runtime()
    repaired = runtime.repair(source, language, explanation)
    if not repaired:
        return None
    return repaired if repaired.strip() and repaired.strip() != source.strip() else None


def run_repair_loop(source: str, language: str = "auto", filename: str | None = None,
                    max_iterations: int = 3, use_ai_repair: bool = True) -> dict:
    settings = get_settings()
    max_iterations = max(1, min(int(max_iterations or 1), settings.repair_max_iterations))
    engine = HybridDetectionEngine()

    working = source
    baseline = engine.analyze(working, language, filename=filename, include_ai=True)
    initial_findings = len(baseline["findings"])
    resolved_keys: set[tuple] = set()
    iterations: list[Iteration] = []
    models_used: list[str] = []

    for index in range(1, max_iterations + 1):
        current = engine.analyze(working, language, filename=filename, include_ai=True)
        candidates = [item for item in current["findings"]
                      if _finding_key(item) not in resolved_keys
                      and (item.get("fix") or item.get("suggestion"))]
        candidates.sort(key=lambda item: (SEVERITY_RANK.get(item["severity"], 0), item.get("confidence") or 0),
                        reverse=True)
        if not candidates:
            break
        target = candidates[0]
        before_keys = {_finding_key(item) for item in current["findings"]}

        patch = deterministic_fix(working, language, target)
        fix_source = "deterministic"
        if patch and patch.get("code"):
            candidate_code = patch["code"]
        elif use_ai_repair and settings.codet5_checkpoint:
            candidate_code = _codebert_repair(working, language, target.get("reason") or target.get("description", ""))
            fix_source = "codet5"
            if candidate_code:
                models_used.append("codet5")
        else:
            candidate_code = None

        if not candidate_code or candidate_code.strip() == working.strip():
            resolved_keys.add(_finding_key(target))
            continue

        if fix_source == "deterministic" and language == "python":
            # a deterministic patch must remain syntactically valid Python
            try:
                ast.parse(candidate_code)
            except SyntaxError:
                iterations.append(Iteration(
                    iteration=index, finding_id=str(target.get("id") or ""),
                    description=target.get("description", ""), category=target.get("category", ""),
                    severity=target.get("severity", ""), line=int(target.get("line") or 0),
                    fix_source=fix_source, applied=False, resolved=False, new_findings=0,
                    code_before=working, code_after=candidate_code))
                resolved_keys.add(_finding_key(target))
                continue
        after = engine.analyze(candidate_code, language, filename=filename, include_ai=True)
        after_keys = {_finding_key(item) for item in after["findings"]}
        target_gone = _finding_key(target) not in after_keys
        new_findings = len(after_keys - before_keys)
        resolved = target_gone and new_findings == 0

        iterations.append(Iteration(
            iteration=index, finding_id=str(target.get("id") or ""), description=target.get("description", ""),
            category=target.get("category", ""), severity=target.get("severity", ""),
            line=int(target.get("line") or 0), fix_source=fix_source, applied=True, resolved=resolved,
            new_findings=new_findings, code_before=working, code_after=candidate_code,
        ))
        if resolved:
            resolved_keys.add(_finding_key(target))
            working = candidate_code
        else:
            # keep the original code; an unverified patch is never accepted as a repair
            resolved_keys.add(_finding_key(target))

    final = engine.analyze(working, language, filename=filename, include_ai=True)
    remaining = final["findings"]
    manual = [{"line": item.get("line"), "category": item.get("category"), "severity": item.get("severity"),
               "description": item.get("description"), "suggestion": item.get("suggestion")}
              for item in remaining if not item.get("fix")]

    return {
        "status": "completed",
        "initial_findings": initial_findings,
        "final_findings": len(remaining),
        "resolved_findings": sum(1 for item in iterations if item.resolved),
        "iterations": [
            {**item.__dict__, "code_before": item.code_before[:4000], "code_after": item.code_after[:4000]}
            for item in iterations
        ],
        "code": working,
        "changed": working.strip() != source.strip(),
        "remaining": remaining,
        "manual_suggestions": manual,
        "models_used": sorted(set(models_used)),
        "max_iterations": max_iterations,
        "limitations": [
            "A correction is only marked resolved when re-analysis confirms the finding disappeared "
            "and no new findings appeared.",
            "Unverified patches are discarded; the original code is kept.",
            "Runtime and logic findings cannot be proven repaired without executing tests in an "
            "isolated sandbox, which is disabled in this deployment.",
        ],
    }
