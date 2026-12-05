"""Current design intent is private and is not input to the profile projector."""
from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, JSON, func
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class DesignIntent(Base):
    __tablename__ = 'atelier_design_intents'
    __table_args__ = (CheckConstraint('revision >= 1', name='ck_atelier_intent_revision'),)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    document: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    reference_product_id: Mapped[int | None] = mapped_column(ForeignKey('products.id', ondelete='SET NULL'))
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
