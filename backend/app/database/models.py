"""SQLAlchemy models; SQLite is the default and PostgreSQL URLs are supported."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, JSON
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow():
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    # Added to the table that already existed: `ensure_user_columns()` performs the ALTER, so an
    # older database keeps its rows instead of being recreated.
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Analysis(Base):
    __tablename__ = "code_analyses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # The account that submitted the code, when one was signed in. NULL means anonymous, which is
    # why unknown ids are denied deletion rather than allowed.
    owner_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"),
                                                 nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    language: Mapped[str] = mapped_column(String(24), index=True)
    source_code: Mapped[str] = mapped_column(Text)
    corrected_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    duration_ms: Mapped[float] = mapped_column(Float, default=0)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    model_status: Mapped[dict] = mapped_column(JSON, default=dict)
    errors = relationship("DetectedError", back_populates="analysis", cascade="all, delete-orphan")


class DetectedError(Base):
    __tablename__ = "detected_errors"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    analysis_id: Mapped[str] = mapped_column(ForeignKey("code_analyses.id", ondelete="CASCADE"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(24), index=True)
    severity: Mapped[str] = mapped_column(String(16), index=True)
    line: Mapped[int] = mapped_column(Integer)
    column: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    code: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    suggestion: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(80))
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    analysis = relationship("Analysis", back_populates="errors")
    fixes = relationship("SuggestedFix", back_populates="error", cascade="all, delete-orphan")


class SuggestedFix(Base):
    __tablename__ = "suggested_fixes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    error_id: Mapped[str] = mapped_column(ForeignKey("detected_errors.id", ondelete="CASCADE"), index=True)
    original_code: Mapped[str] = mapped_column(Text)
    fixed_code: Mapped[str] = mapped_column(Text)
    fix_source: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="suggested")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    error = relationship("DetectedError", back_populates="fixes")


class ModelInformation(Base):
    __tablename__ = "model_information"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    provider_id: Mapped[str] = mapped_column(String(255))
    task: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), default="not_configured")
    checkpoint_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TrainingRecord(Base):
    __tablename__ = "training_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    model_name: Mapped[str] = mapped_column(String(80), index=True)
    dataset_path: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    logs: Mapped[str] = mapped_column(Text, default="")
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    checkpoint_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DatasetInformation(Base):
    __tablename__ = "dataset_information"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    source_url: Mapped[str] = mapped_column(Text)
    languages: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(40), default="not_imported")
    records_count: Mapped[int] = mapped_column(Integer, default=0)
    raw_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str] = mapped_column(Text)
    capabilities: Mapped[list] = mapped_column(JSON, default=list)
    import_hint: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DeveloperFeedback(Base):
    __tablename__ = "developer_feedback"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    analysis_id: Mapped[str] = mapped_column(ForeignKey("code_analyses.id", ondelete="CASCADE"), index=True)
    error_id: Mapped[str | None] = mapped_column(ForeignKey("detected_errors.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(16), index=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_code: Mapped[str] = mapped_column(Text)
    fixed_code: Mapped[str] = mapped_column(Text)
    error_type: Mapped[str] = mapped_column(String(24))
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    eligible_for_training: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Project(Base):
    """A saved ZIP project analysis: what was measured, not a placeholder row."""
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"),
                                                 nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    archive_name: Mapped[str] = mapped_column(String(255))
    archive_bytes: Mapped[int] = mapped_column(Integer, default=0)
    languages: Mapped[list] = mapped_column(JSON, default=list)
    totals: Mapped[dict] = mapped_column(JSON, default=dict)
    report: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class RevokedToken(Base):
    """A logged-out token, recorded so the revocation outlives this process.

    The original implementation kept revoked `jti` values in a process-local set: a restart forgot
    every logout, and a second worker never knew about them. Requirement FR-7 asks for logout to
    actually end the session, so the revocation is a row. Expired rows are pruned opportunistically --
    a token past its `exp` cannot be replayed anyway, so the row is dead weight after that.
    """
    __tablename__ = "revoked_tokens"
    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RateLimitBucket(Base):
    """A sliding-window counter that survives a restart and is shared between workers.

    Requirement NFR-4 asks for rate limiting. An in-process `deque` gives each process its own
    budget, so N workers allow N times the configured limit, and a restart resets everything. This
    table holds one row per (key, window-start-second) with a hit count, which is the smallest thing
    that is still correct across processes.
    """
    __tablename__ = "rate_limit_buckets"
    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    window_start: Mapped[int] = mapped_column(Integer, primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PasswordResetToken(Base):
    """A single-use password-reset token.

    Requirement FR-10. Only the SHA-256 of the token is stored, so a leaked database dump cannot be
    turned into working reset links; the plaintext exists only in the email that was sent. Single use
    is enforced by `used_at`, and the row expires on its own schedule.
    """
    __tablename__ = "password_reset_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
