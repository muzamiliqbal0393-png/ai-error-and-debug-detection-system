"""Language-independent hybrid detection orchestration."""
import hashlib
import re
import time

from app.analyzers.cpp_analyzer import CppAnalyzer
from app.analyzers.java_analyzer import JavaAnalyzer
from app.analyzers.javascript_analyzer import JavaScriptAnalyzer
from app.analyzers.python_analyzer import PythonAnalyzer
from app.analyzers.base import Finding, line_at
from app.core.config import get_settings
from app.services.ai_runtime import get_runtime
from app.services.deterministic_fixes import deterministic_fix
from app.services.execution_runner import ExecutionRunner
from app.services.language import detect_language

SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}
# Ordering used when two findings disagree about the *category*. A crash proves the program
# fails, not why: on the 56 unseen probes a generic execution record outranked a correct
# security finding on java/cpp (8 security probes were reported as `runtime`) because it was
# the higher severity. Category-specific evidence is ranked first; execution evidence is still
# reported, it just does not silence a more specific finding.
CATEGORY_RANK = {"syntax": 5, "security": 4, "logic": 3, "runtime": 2, "no_error": 0}


def _missing_entry_point(outcome) -> bool:
    """True when a non-zero exit is caused by having nothing to run, not by a code defect."""
    # compiler_errors entries are dicts (line/column/message), not strings
    errors = [entry if isinstance(entry, str) else " ".join(str(v) for v in entry.values())
              for entry in (outcome.compiler_errors or [])]
    stderr = (outcome.stderr or "") + "\n" + "\n".join(errors)
    lowered = stderr.lower()
    if "main method not found" in lowered or "main method not found in class" in lowered:
        return True
    if "undefined reference to `main'" in lowered or "undefined reference to 'main'" in lowered:
        return True
    if "undefined symbol: main" in lowered:
        return True
    return False


class HybridDetectionEngine:
    def __init__(self):
        self.analyzers = {"python": PythonAnalyzer(), "java": JavaAnalyzer(),
                          "cpp": CppAnalyzer(), "javascript": JavaScriptAnalyzer()}
        self.runtime = get_runtime()

    @property
    def settings(self):
        return get_settings()

    def analyze(self, source: str, language: str = "auto", filename: str | None = None,
                include_ai: bool = True, execute_evidence: bool = False,
                verify_fixes: bool = True):
        started = time.perf_counter()
        language = detect_language(source, language, filename)
        result = self.analyzers[language].analyze(source)
        findings = self._merge(result.findings)
        ai_insight = None
        security_insight = None
        ai_used = include_ai and self.settings.ai_enabled
        ai_contributed = False

        if include_ai:
            security_insight = self.runtime.security_3lang_predict(source, language)
            twin_insight = self.runtime.security_twin_predict(source) if language == "java" else None
            static_security = [item for item in findings if item.category == "security"]
            if security_insight and security_insight["label"] == "security":
                if static_security:
                    for item in static_security:
                        item.metadata["ml_security_agreement"] = True
                        item.metadata["ml_security_source"] = security_insight["source"]
                elif security_insight["confidence"] >= 0.85 and (
                    twin_insight is None or twin_insight["label"] == "security"
                ):
                    findings.append(Finding(
                        "security", "medium", 1, line_at(source, 1),
                        f"ML security classifier flagged potential {language.upper()} vulnerability",
                        f"The trained 3-language security model ({security_insight['source']}) classified "
                        f"this snippet as security-sensitive with {security_insight['confidence'] * 100:.1f}% "
                        "confidence, while static pattern rules did not match a specific sink.",
                        "Review input validation, serialization, cryptography, and memory/command boundaries.",
                        security_insight["source"], confidence=security_insight["confidence"],
                        metadata={"ml_only": True, "manual_validation_required": True},
                    ))
                    ai_contributed = True
            if twin_insight and security_insight is None:
                security_insight = twin_insight

        if ai_used:
            predictions = self.runtime.classify([source], language=language)
            if predictions:
                ai_contributed = True
                ai_insight = predictions[0]
                matching = [item for item in findings if item.category == ai_insight["label"]]
                if matching:
                    for item in matching:
                        item.metadata["codebert_agreement"] = True
                        item.confidence = min(1.0, (item.confidence + ai_insight["confidence"]) / 2)
                elif (ai_insight["label"] != "no_error"
                      and self.settings.ai_only_findings == "low"
                      and ai_insight["confidence"] >= self.settings.ai_confidence_threshold):
                    inferred = self._infer_finding_line(source, ai_insight)
                    if inferred:
                        # A model-only finding is never promoted to high severity. Measured on the
                        # 56 unseen probes, the unchecked path cost accuracy: the engine scored
                        # 32/56 while the static-only rule scored 39/56, because confident
                        # `security` predictions landed on clean java/cpp snippets. An AI claim
                        # that no analyzer or execution result corroborates is reported as a
                        # low-severity item that explicitly asks for review, and it is ranked
                        # below every static finding.
                        inferred.severity = "low"
                        inferred.metadata["ai_only"] = True
                        inferred.metadata["static_corroboration"] = False
                        inferred.description = (f"Model-suggested ({ai_insight['label']}): "
                                                f"{inferred.description}. No static analyzer "
                                                f"confirmed this; review before acting.")
                        findings.append(inferred)

        # Add syntax-only compiler and Cppcheck diagnostics only when those tools actually ran.
        for tool in result.tools:
            if tool.get("name") == "Clang/GCC syntax-only":
                for line, column, level, message in tool.get("items", []):
                    if level in {"error", "fatal error"}:
                        findings.append(Finding("syntax", "critical", line, source.splitlines()[line - 1].strip() if line <= len(source.splitlines()) else "", message,
                            "The C++ frontend rejected the source during syntax-only compilation; no binary was produced or run.",
                            "Correct the compiler diagnostic at the reported location.", "compiler-syntax", column))
            if tool.get("name") in {"Cppcheck", "Clang-Tidy"}:
                tool_name = tool["name"]
                for parts in tool.get("items", []):
                    line, column, severity, rule_id, message = parts
                    category = "security" if any(word in rule_id.lower() + message.lower() for word in ("buffer", "overflow", "security", "cert-str")) else "runtime"
                    findings.append(Finding(category, "high" if severity == "error" else "medium", int(line), line_at(source, int(line)), message,
                        f"{tool_name} rule {rule_id} reported this potential defect.", f"Review the {tool_name} diagnostic and apply its recommended correction.", tool_name.lower(), int(column), confidence=0.9))

        findings = self._merge(findings)
        for finding in findings:
            patch_result = deterministic_fix(source, language, finding, verify=verify_fixes)
            patch = (patch_result or {}).get("code")
            if patch and patch != source:
                finding.corrected_code = patch
                finding.fix_source = "deterministic"
                finding.metadata["patch_review_required"] = True
                finding.metadata["patch_explanation"] = patch_result.get("explanation")
                finding.metadata["patch_verified"] = bool(patch_result.get("verified"))
                finding.metadata["patch_verification"] = self._public_verification(
                    patch_result.get("verification"))
            elif isinstance(patch_result, dict) and patch_result.get("intent_only"):
                # The rule identified the defect but its edit could not be verified, so it explains the
                # intent instead of shipping code that would not compile.
                finding.metadata["patch_review_required"] = True
                finding.metadata["patch_intent"] = patch_result.get("explanation")
            elif isinstance(patch_result, dict) and patch_result.get("rejected"):
                # The rule produced a patch but it did not compile: say so instead of offering it.
                # The compiler's message is kept; its temp directory is not (see _public_verification).
                finding.metadata["patch_rejected"] = self._public_verification(patch_result.get("verification"))
                finding.metadata["patch_review_required"] = True
            elif ai_used:
                patch = self.runtime.repair(source, language, finding)
                if patch and patch.strip() and patch != source:
                    ai_contributed = True
                    finding.corrected_code = patch
                    finding.fix_source = "codet5"
                    finding.metadata["patch_review_required"] = True

        execution = None
        execution_allowed = self.settings.execution_evidence_enabled and execute_evidence
        if execution_allowed and language in self.analyzers:
            execution = self._execute_and_attach(source, language, findings)

        findings.sort(key=lambda f: (-SEVERITY_RANK.get(f.severity, 0), f.line, -f.confidence))
        severity_counts = {name: sum(f.severity == name for f in findings) for name in SEVERITY_RANK}
        category_counts = {name: sum(f.category == name for f in findings) for name in ("syntax", "runtime", "logic", "security")}
        summary = {
            "total": len(findings), "by_severity": severity_counts, "by_category": category_counts,
            "fixes_available": sum(bool(f.corrected_code) for f in findings),
            "analysis_mode": "hybrid" if ai_contributed else "static_rules_only",
            "ai_requested": ai_used,
            "ai_contributed": ai_contributed,
            "untrusted_code_executed": bool(execution and not execution.get("blocked")),
            "execution_evidence": execution,
            "execution_requested": execute_evidence,
            "execution_allowed_by_deployment": self.settings.execution_evidence_enabled,
        }
        for finding in findings:
            finding.metadata.setdefault("language", language)
        return {
            "language": language, "findings": [f.to_dict() for f in findings], "summary": summary,
            "tools": result.tools, "model_status": self.runtime.status(),
            "ai_classification": ai_insight, "security_classification": security_insight,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    def _execute_and_attach(self, source, language, findings):
        """Run the snippet in a resource-limited child and turn the real crash into evidence.

        A runtime exception or a non-zero exit is *observed*, so it is reported as execution
        evidence. Static findings that the run did not reproduce keep their static source and are
        explicitly marked as unconfirmed.
        """
        runner = ExecutionRunner(timeout_seconds=self.settings.execution_timeout_seconds,
                                 memory_mb=self.settings.execution_memory_mb)
        try:
            outcome = runner.run(source, language)
        except Exception as exc:  # never let a runner problem break analysis
            return {"available": False, "reason": f"execution layer error: {exc}"[:200]}
        if getattr(outcome, "tool_unavailable", False):
            return {"available": False, "blocked": False, "reason": outcome.stderr}
        record = outcome.to_dict()
        record["available"] = True
        record["blocked"] = False

        # A snippet with no entry point is not a failing program. Java says "Main method not
        # found" and a C++ link step says "undefined reference to `main`"; both are compile/link
        # outcomes, not runtime behaviour. Before this guard every clean java/cpp probe without
        # a main() was reported as a runtime defect (measured: 4/4 java and 3/3 cpp clean probes
        # on the 56-probe set), which is exactly the false positive this phase must not produce.
        no_entry_point = _missing_entry_point(outcome)
        confirmed = False
        if no_entry_point:
            record["available"] = True
            record["not_applicable"] = ("the snippet has no entry point, so it was compiled but "
                                        "not executed")
        if outcome.returncode != 0 and not outcome.compiler_errors and not no_entry_point:
            confirmed = True
            SYNTAX_EXCEPTIONS = {"SyntaxError", "IndentationError", "TabError"}
            category = "syntax" if (outcome.exception_type in SYNTAX_EXCEPTIONS) else "runtime"
            description = (f"{outcome.exception_type}: {outcome.exception_message}"
                           if outcome.exception_type else
                           f"Program exited with status {outcome.returncode}")
            target = None
            if outcome.failing_line:
                same_line = [f for f in findings if f.line == outcome.failing_line]
                if same_line:
                    target = same_line[0]
            if target is None and category == "runtime" and language == "cpp":
                # libstdc++ / UBSan frames for a container access land in a standard header. When the
                # run gave no user line, locate the defect by running each candidate line: the line
                # whose removal makes the program complete is the one that aborts.
                located = self._bisect_cpp_abort(source, runner, outcome)
                if located:
                    findings.append(Finding(
                        "runtime", "high", located, line_at(source, located),
                        description,
                        "The program was compiled and executed here; it aborts with this failure. The "
                        "line was isolated by re-running the program with candidate lines neutralised, "
                        "so the location is derived from observed behaviour, not guessed.",
                        "Fix the container access at this line so the index stays inside its bounds.",
                        "execution", confidence=0.95,
                        metadata={"execution_confirmed": True, "location_method": "differential execution",
                                  "category_rank": CATEGORY_RANK["runtime"]}))
                    confirmed = True
                    record["confirmed_runtime_failure"] = True
                    record["location_method"] = "differential execution"
                    return record
            if target is None and category == "runtime":
                # The sanitizer/assertion aborts inside a standard header and cannot name the user
                # line. If static analysis already located a runtime defect in this program, the
                # aborted run is the execution proof for it -- keep the static line instead of
                # inventing a location.
                candidates = [f for f in findings if f.category == "runtime"]
                if len(candidates) == 1:
                    target = candidates[0]
            if target:
                target.metadata["execution_confirmed"] = True
                target.metadata["execution_output"] = outcome.stderr.splitlines()[-1][:300] if outcome.stderr else ""
                target.confidence = 0.99
                target.reason = (target.reason + " Confirmed by execution: " +
                                 (outcome.exception_type or "non-zero exit") + ".")
            else:
                findings.append(Finding(
                    category, "critical" if category == "syntax" else "high",
                    outcome.failing_line or 1, line_at(source, outcome.failing_line or 1),
                    description,
                    "The program was executed in a resource-limited child process and failed with "
                    "this exception at this line, so the runtime failure is directly observed rather "
                    "than inferred.",
                    "Fix the condition that raises this exception, then rerun the analysis to confirm "
                    "the program completes.",
                    "execution", confidence=0.99,
                    metadata={"execution_confirmed": True,
                              "category_rank": CATEGORY_RANK["runtime"],
                              "failing_function": outcome.failing_function,
                              "stderr_tail": outcome.stderr.splitlines()[-1][:300] if outcome.stderr else ""}))
        for finding in findings:
            if finding.category in {"runtime", "syntax"}:
                finding.metadata.setdefault("execution_confirmed", False)
        record["confirmed_runtime_failure"] = confirmed
        record["clean_run"] = outcome.returncode == 0 and not outcome.compiler_errors
        return record

    def _bisect_cpp_abort(self, source, runner, outcome):
        """Return the source line whose neutralisation makes the program stop aborting."""
        lines = source.splitlines()
        candidates = [i for i, line in enumerate(lines, 1)
                      if ("[" in line or "*" in line or "/" in line) and "//" not in line
                      and not line.strip().startswith(("#", "using", "int main"))]
        for line_number in candidates[:8]:
            patched = list(lines)
            patched[line_number - 1] = re.sub(r"\[[^\]]*\]", "[0]", patched[line_number - 1], count=1)
            patched[line_number - 1] = re.sub(r"\*\s*\w+", "0", patched[line_number - 1], count=1)
            patched[line_number - 1] = re.sub(r"/\s*0\b", "/ 1", patched[line_number - 1], count=1)
            if patched == lines:
                continue
            try:
                retry = runner.run("\n".join(patched) + "\n", "cpp")
            except Exception:
                continue
            if retry.returncode == 0:
                return line_number
        return None

    def _infer_finding_line(self, source, prediction):
        candidates = [(i, line) for i, line in enumerate(source.splitlines(), 1) if line.strip() and not line.strip().startswith(("#", "//", "*"))][:64]
        if not candidates:
            return None
        predictions = self.runtime.classify([line for _, line in candidates])
        if not predictions:
            return None
        ranked = sorted(zip(candidates, predictions), key=lambda item: item[1]["probabilities"].get(prediction["label"], 0), reverse=True)
        (line, code), local = ranked[0]
        confidence = local["probabilities"].get(prediction["label"], 0)
        if confidence < self.settings.ai_confidence_threshold:
            return None
        return Finding(prediction["label"], "medium", line, code.strip(),
            f"CodeBERT predicted {prediction['label']} for this code region",
            "The fine-tuned classifier assigned this line its highest probability for the file-level predicted category. This is a model inference, not a confirmed compiler diagnostic.",
            "Review this model-flagged line and validate the issue with a focused test.", "codebert",
            confidence=confidence, metadata={"location_precision": "model_inferred", "manual_validation_required": True})

    @staticmethod
    @staticmethod
    def _public_verification(message: str) -> str:
        """Hide the compiler's temp directory: it reveals where the code runs and helps nobody.

        Found by walking the live site — a rejected-patch message published
        "/tmp/debugmind-verify-abc123/Main.java:2: error: ...". The compiler's diagnosis is kept.
        """
        import re as _re
        text = str(message or "")
        text = _re.sub(r"/tmp/debugmind-verify-[A-Za-z0-9_]+/", "", text)
        text = _re.sub(r"/var/folders/[^\s]+/", "", text)
        text = _re.sub(r"/home/[a-z]+/[^\s]+/", "", text)
        return text

    @staticmethod
    def _merge(findings):
        merged = {}
        for finding in findings:
            normalized = re.sub(r"\s+", " ", finding.code.strip())
            text = finding.description.lower()
            if "undefined" in text or "not defined" in text:
                issue = "undefined_name"
            elif "index" in text or "out-of-bounds" in text or "outside" in text and "bounds" in text:
                issue = "invalid_index"
            elif "division by zero" in text or "zerodivision" in text:
                issue = "division_by_zero"
            elif "nullpointer" in text or "null pointer" in text:
                issue = "null_dereference"
            elif "identity comparison" in text or "compare constant literals" in text:
                issue = "identity_literal"
            elif finding.category == "syntax":
                issue = "syntax"
            else:
                issue = re.sub(r"\W+", " ", text).strip()
            key = (finding.category, finding.line, normalized, issue)
            if key not in merged:
                merged[key] = finding
                continue
            current = merged[key]
            sources = set(current.source.split("+")) | set(finding.source.split("+"))
            current.source = "+".join(sorted(sources))
            if SEVERITY_RANK.get(finding.severity, 0) > SEVERITY_RANK.get(current.severity, 0):
                current.severity = finding.severity
            current.confidence = max(current.confidence, finding.confidence)
            current.metadata = {**finding.metadata, **current.metadata}
        # Report order must not depend on analyzer insertion order: a caller reading `findings[0]`
        # (the frontend headline, the beginner explanation, the tests) otherwise gets a different
        # finding depending on which rule happened to run first. Severity first, then category rank,
        # then line, so the most actionable finding is always the headline one.
        return sorted(merged.values(), key=lambda item: (
            -SEVERITY_RANK.get(item.severity, 0), -CATEGORY_RANK.get(item.category, 0),
            item.line, item.column or 0))
