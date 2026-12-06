"""Optional isolated execution contract. Disabled and unused by the static analyzer by default.

A production deployment should run this in a separate worker with a locked-down container
runtime, unprivileged UID, no network, read-only root FS, dropped capabilities, seccomp,
CPU/memory/PID limits and an ephemeral tmpfs. Never mount the host Docker socket into the API.
"""
from app.core.config import get_settings


class SandboxDisabledError(RuntimeError):
    pass


class IsolatedExecutionService:
    def __init__(self):
        self.settings = get_settings()

    def execute(self, source: str, language: str):
        if not self.settings.sandbox_execution_enabled:
            raise SandboxDisabledError(
                "Untrusted code execution is disabled. Static analysis does not require execution. "
                "Deploy the documented isolated worker before enabling this capability."
            )
        raise NotImplementedError("Provision the isolated non-root container worker described in documentation/SECURITY.md")
