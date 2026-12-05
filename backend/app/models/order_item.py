from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String, UniqueConstraint, Uuid
from uuid import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from .order import Order
    from .product import Product


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("order_id", "product_id", name="uq_order_items_order_product"),
        CheckConstraint("quantity > 0", name="ck_order_items_quantity"),
        CheckConstraint("unit_price_vnd >= 0 AND line_total_vnd = unit_price_vnd * quantity", name="ck_order_items_amounts"),
        CheckConstraint("(source = 'catalog' AND product_id IS NOT NULL AND sku IS NOT NULL AND custom_design_id IS NULL AND custom_reference IS NULL) OR (source = 'custom' AND product_id IS NULL AND sku IS NULL AND custom_design_id IS NOT NULL AND custom_reference IS NOT NULL AND quantity = 1)", name="ck_order_items_source"),
        UniqueConstraint('custom_design_id', name='uq_order_items_custom_design'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False)
    source: Mapped[str] = mapped_column(String(8), nullable=False, server_default='catalog')
    custom_design_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey('atelier_designs.id', name='fk_order_items_custom_design', ondelete='RESTRICT'))
    custom_reference: Mapped[str | None] = mapped_column(String(64))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=True, index=True)
    sku: Mapped[str | None] = mapped_column(String(50), nullable=True)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(nullable=False)
    unit_price_vnd: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    line_total_vnd: Mapped[Decimal] = mapped_column(Numeric(38, 2), nullable=False)

    order: Mapped["Order"] = relationship("Order", back_populates="items")
    product: Mapped["Product"] = relationship("Product")
