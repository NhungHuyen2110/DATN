"""Private PostgreSQL ownership; graph identifiers are random, never user IDs."""
import uuid
from sqlalchemy import ForeignKey, String, JSON, Integer, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class DesignBrief(Base):
    __tablename__ = 'atelier_briefs'
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    preferences: Mapped[dict] = mapped_column(JSON, nullable=False)


class PreferenceProfile(Base):
    __tablename__ = 'atelier_profiles'
    __table_args__ = (CheckConstraint('generation >= 1', name='ck_atelier_generation'),)
    # Nullable ownership preserves a tombstone for graph cleanup after user deletion.
    graph_key: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), unique=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    synced_fingerprint: Mapped[str | None] = mapped_column(String(64))
