"""Application configuration. All paths and model settings can be overridden by environment."""
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_prefix="DEBUG_", extra="ignore"
    )

    app_name: str = "DebugMind AI"
    version: str = "1.0.0"
    environment: str = "development"
    database_url: str = f"sqlite:///{PROJECT_ROOT / 'backend' / 'debugmind.db'}"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    cors_origin_regex: str = r"https://.*\.vercel\.app"
    max_upload_bytes: int = 1_000_000
    max_source_chars: int = 200_000
    analyzer_timeout_seconds: int = 12
    ai_enabled: bool = False
    ai_confidence_threshold: float = Field(default=0.72, ge=0.0, le=1.0)
    # How an uncorroborated model prediction is surfaced:
    #   "insight" (default) - only in `ai_classification`, never as a finding
    #   "low"               - also as a low-severity finding that asks for review
    # Measured on the 56 unseen probes: "low" scored 33/56, "insight" is what the numbers below
    # are reported for. Neither is allowed to outrank or replace a static finding.
    ai_only_findings: str = Field(default="insight")
    codebert_checkpoint: str = ""
    codet5_checkpoint: str = ""
    # Juliet-twin security/clean classifier. A 46 KB TF-IDF model, not a transformer: on held-out
    # twin pairs the transformer scores 0.50 (it predicts `security` for every record) while this
    # scores 0.94, and 0.87 on CWE categories it never saw. See ml/training/
    # train_security_twin_classifier.py for the measurement.
    security_twin_checkpoint: str = ""
    security_3lang_checkpoint: str = ""
    defect_3lang_checkpoint: str = ""
    starcoder_model: str = ""
    # Kept as `starcoder_model` so existing deployments' env vars keep working, but the field
    # now means "the local code-explanation model", which is not StarCoder2 on this host.
    explainer_max_param_gb: float = Field(default=2.0, gt=0)
    explainer_timeout_seconds: float = Field(default=90.0, gt=0)
    explainer_max_input_tokens: int = Field(default=768, ge=64)
    explainer_max_new_tokens: int = Field(default=160, ge=16)
    model_device: str = "auto"
    javaparser_command: str = ""
    pmd_command: str = ""
    spotbugs_command: str = ""
    # Path to a SpotBugs distribution directory (contains bin/spotbugs) or the launcher itself.
    spotbugs_home: str = ""
    # auto = docker when available, else a resource-limited child process, else unavailable
    spotbugs_mode: str = "auto"
    spotbugs_timeout: int = 60
    spotbugs_xmx: str = "512m"
    cppcheck_command: str = "cppcheck"
    clang_tidy_command: str = "clang-tidy"
    cxx_command: str = "c++"
    sandbox_execution_enabled: bool = False
    execution_evidence_enabled: bool = True  # deployment gate; a request must also opt in
    execution_timeout_seconds: int = 8
    execution_memory_mb: int = 512
    serverless_mode: bool = False
    repair_max_iterations: int = 4
    auth_enabled: bool = False
    api_tokens: str = ""
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 60
    rate_limit_window_seconds: int = 60
    # Store counters in the database so the limit is shared between workers and survives a restart.
    # Set false only if the database is the thing being rate-limited.
    rate_limit_persistent: bool = True
    # Password reset (FR-10). With no SMTP host configured the reset link is written to the log
    # and the API says so -- it never silently pretends an email was sent.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "no-reply@debugmind.local"
    smtp_use_tls: bool = True
    # HTTPS email transports (work on free PaaS hosts like Render Free Tier that block SMTP ports 25/465/587).
    resend_api_key: str = ""
    brevo_api_key: str = ""
    reset_email_webhook_url: str = ""
    reset_email_webhook_token: str = ""
    password_reset_ttl_minutes: int = 30
    password_reset_base_url: str = "http://localhost:5173"
    # Applying a reviewed fix writes to disk, so it is opt-in. Every write keeps a backup.
    fix_apply_enabled: bool = False
    project_upload_max_bytes: int = 20_000_000
    project_max_files: int = 400
    # Absolute path to a built frontend (Vite `dist`). Empty means "API only", which is the
    # development default; `/api/health` reports `frontend: "disabled"` so it is never guessed.
    frontend_dist_dir: str = ""
    # Must match the length the adapter was trained at. The v9 adapter trains at 96 and v14 at
    # 128; serving a 96/128-trained model at 256 both changes the input distribution and costs
    # memory the reference host does not have.
    classifier_max_length: int = 128
    # Optional remote PyTorch ML worker URL (e.g., Modal / Colab / dedicated GPU/CPU node)
    # so lightweight API hosts can run CodeBERT v14, CodeT5 v7, and Qwen Explainer without OOM.
    ml_remote_url: str = ""
    ml_remote_timeout_seconds: float = Field(default=60.0, gt=0)

    @property
    def cors_origin_list(self) -> List[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def project_root(self) -> Path:
        return PROJECT_ROOT


@lru_cache
def get_settings() -> Settings:
    return Settings()
