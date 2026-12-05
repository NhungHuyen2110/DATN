"""Customer's immutable response to one official quote."""
from datetime import datetime
from uuid import UUID
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class AtelierQuoteResponse(Base):
    __tablename__ = 'atelier_quote_responses'
    __table_args__ = (
        CheckConstraint("decision IN ('accepted','declined')", name='ck_atelier_quote_decision'),
        CheckConstraint("quote_sha256 ~ '^[0-9a-f]{64}$'", name='ck_atelier_quote_response_hash'),
        CheckConstraint('reason IS NULL OR length(reason) <= 2000', name='ck_atelier_quote_response_reason'),
    )
    design_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey('atelier_designs.id', ondelete='RESTRICT'), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    quote_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(8), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    responded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
