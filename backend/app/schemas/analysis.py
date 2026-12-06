from typing import Literal
from pydantic import BaseModel, Field, field_validator


class AnalyzeRequest(BaseModel):
    code: str = Field(min_length=1, max_length=200_000)
    language: str = "auto"
    filename: str | None = Field(default=None, max_length=255)
    include_ai: bool = True
    # Untrusted code is executed only when the caller explicitly asks for runtime evidence.
    # Default off: analysis stays purely static unless a deployment has opted in.
    execute_evidence: bool = False
    # Verify every generated patch by re-parsing / re-compiling the patched source.
    verify_fixes: bool = True

    @field_validator("language")
    @classmethod
    def supported_language(cls, value: str):
        from app.services.language import ALIASES
        normalized = value.lower().strip()
        aliases = {**ALIASES, "auto": "auto"}
        normalized = aliases.get(normalized, normalized)
        supported = {"auto", "python", "java", "cpp", "javascript"}
        if normalized not in supported:
            raise ValueError(
                "Supported languages are auto, python, java, cpp, and javascript")
        return normalized

    @field_validator("code")
    @classmethod
    def safe_text(cls, value: str):
        if "\x00" in value:
            raise ValueError("NUL bytes are not accepted")
        if not value.strip():
            raise ValueError("Source code cannot be blank")
        return value


class FormatRequest(BaseModel):
    code: str = Field(min_length=1, max_length=200_000)
    language: str

    @field_validator("language")
    @classmethod
    def format_language(cls, value: str):
        normalized = {"c++": "cpp", "py": "python"}.get(value.lower(), value.lower())
        if normalized not in {"python", "java", "cpp"}:
            raise ValueError("Formatting supports python, java, and cpp")
        return normalized


class FixRequest(BaseModel):
    analysis_id: str
    error_id: str
    use_ai: bool = True


class FixValidateRequest(BaseModel):
    """A proposed correction the developer wants checked before applying."""
    corrected_code: str = Field(min_length=1, max_length=200_000)
    language: str = "python"
    original_code: str | None = Field(default=None, max_length=200_000)


class FixApplyRequest(FixValidateRequest):
    """An approved correction. `path` is resolved inside the configured workspace root only."""
    path: str = Field(min_length=1, max_length=1024)
    expected_original_sha256: str | None = Field(default=None, max_length=64)
    analysis_id: str | None = None


class ExplainRequest(BaseModel):
    code: str = Field(min_length=1, max_length=200_000)
    language: str = "python"
    category: str
    description: str
    line: int = Field(ge=1)
    suggestion: str = ""


class FeedbackRequest(BaseModel):
    analysis_id: str
    error_id: str | None = None
    action: Literal["accepted", "rejected"]
    original_code: str = Field(min_length=1, max_length=200_000)
    fixed_code: str = Field(min_length=1, max_length=200_000)
    error_type: str = "logic"
    comment: str | None = Field(default=None, max_length=2000)


class TrainRequest(BaseModel):
    model_type: Literal["codebert", "codet5"]
    dataset_path: str
    pretrained_model: str | None = None
    epochs: int = Field(default=3, ge=1, le=50)
    batch_size: int = Field(default=8, ge=1, le=128)
    learning_rate: float = Field(default=2e-5, gt=0, le=0.01)
    max_length: int = Field(default=256, ge=32, le=1024)


class RepairLoopRequest(BaseModel):
    code: str = Field(min_length=1)
    language: str = "auto"
    filename: str | None = None
    max_iterations: int = Field(default=3, ge=1, le=4)
    use_ai_repair: bool = True
