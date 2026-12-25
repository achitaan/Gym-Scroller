from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class UtcDateTime(TypeDecorator):
    """Timezone-aware on both databases. SQLite drops the offset, so values are stored as UTC."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.astimezone(UTC) if value else None

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UtcDateTime, dict[str, Any]: JSON}


def _user_fk() -> Mapped[str]:
    return mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    hevy_user_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    username: Mapped[str | None] = mapped_column(String(255))
    profile_pic: Mapped[str | None] = mapped_column(Text)
    units: Mapped[str] = mapped_column(String(16), default="metric")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    body_measurements_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    last_sync_at: Mapped[datetime | None]
    events_since: Mapped[datetime | None]
    templates_synced_at: Mapped[datetime | None]
    history_partial: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime | None] = mapped_column(index=True)      # demo users only


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"
    user_id: Mapped[str] = _user_fk()
    access_token: Mapped[str] = mapped_column(Text)                      # Fernet ciphertext
    refresh_token: Mapped[str] = mapped_column(Text)                     # Fernet ciphertext
    expires_at: Mapped[datetime]


class BrowserSession(Base):
    __tablename__ = "browser_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime] = mapped_column(index=True)


class WorkoutRow(Base):
    __tablename__ = "workouts"
    user_id: Mapped[str] = _user_fk()
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    start_time: Mapped[datetime]
    doc: Mapped[dict[str, Any]]
    __table_args__ = (Index("ix_workouts_user_start", "user_id", "start_time"),)


class TemplateRow(Base):
    __tablename__ = "exercise_templates"
    user_id: Mapped[str] = _user_fk()
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    doc: Mapped[dict[str, Any]]


class RoutineRow(Base):
    __tablename__ = "routines"
    user_id: Mapped[str] = _user_fk()
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    doc: Mapped[dict[str, Any]]


class BodyWeightRow(Base):
    __tablename__ = "body_weights"
    user_id: Mapped[str] = _user_fk()
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    weight_kg: Mapped[float] = mapped_column(Float)


class AnalysisRow(Base):
    __tablename__ = "analyses"
    user_id: Mapped[str] = _user_fk()
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime]
    lift: Mapped[str] = mapped_column(String(16))
    doc: Mapped[dict[str, Any]]
    __table_args__ = (Index("ix_analyses_user_created", "user_id", "created_at"),)


class ExperimentRow(Base):
    __tablename__ = "experiments"
    user_id: Mapped[str] = _user_fk()
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime]
    doc: Mapped[dict[str, Any]]


class ProposalRow(Base):
    __tablename__ = "proposals"
    user_id: Mapped[str] = _user_fk()
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime]
    doc: Mapped[dict[str, Any]]


class CoachNoteRow(Base):
    __tablename__ = "coach_notes"
    user_id: Mapped[str] = _user_fk()
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime]
    doc: Mapped[dict[str, Any]]


class CallRow(Base):
    __tablename__ = "calls"
    user_id: Mapped[str] = _user_fk()
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime]
    doc: Mapped[dict[str, Any]]                                          # numbers the lifter may not see yet included


# ---------- AI apps connected by the user: we are the authorization server here, not the client ----------
class AiClientRow(Base):
    """An app that registered itself. Belongs to no user and holds no user data."""
    __tablename__ = "ai_clients"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    doc: Mapped[str] = mapped_column(Text)                               # Fernet ciphertext: it includes the secret
    network: Mapped[str] = mapped_column(String(64), index=True, server_default="")     # keyed hash
    created_at: Mapped[datetime] = mapped_column(index=True)


class AiRequestRow(Base):
    """Waiting for the user's decision. Not tied to a user until somebody signed in decides."""
    __tablename__ = "ai_requests"
    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), ForeignKey("ai_clients.id", ondelete="CASCADE"), index=True)
    doc: Mapped[dict[str, Any]]
    expires_at: Mapped[datetime] = mapped_column(index=True)


class AiConnectionRow(Base):
    __tablename__ = "ai_connections"
    __table_args__ = (Index("ix_ai_connections_user_id_client_id", "user_id", "client_id", unique=True),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"))
    client_id: Mapped[str] = mapped_column(String(64), ForeignKey("ai_clients.id", ondelete="CASCADE"), index=True)
    app_name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))
    returns_to: Mapped[str] = mapped_column(String(255))
    shares_training: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]


class AiTokenRow(Base):
    """Authorization codes, access tokens and refresh tokens, as keyed hashes."""
    __tablename__ = "ai_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ai_connections.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(8))                      # code | access | refresh
    doc: Mapped[dict[str, Any]]                                          # what a code must be redeemed with
    expires_at: Mapped[datetime] = mapped_column(index=True)
    used_at: Mapped[datetime | None]


USER_TABLES = [OAuthToken, BrowserSession, WorkoutRow, TemplateRow, RoutineRow, BodyWeightRow, AnalysisRow,
               ExperimentRow, ProposalRow, CoachNoteRow, CallRow, AiConnectionRow, AiTokenRow]
