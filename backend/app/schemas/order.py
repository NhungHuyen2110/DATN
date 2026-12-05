from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.auth import RegisterRequest
from app.schemas.coupon import CouponCode
from app.schemas.cart_selection import CartItemIDs
from app.schemas.cart import AddCartItem


OrderStatus = Literal["pending", "confirmed", "packing", "shipping", "delivered", "cancelled"]


class CheckoutScope(BaseModel):
    cart_item_ids: CartItemIDs | None = None
    buy_now: AddCartItem | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        if (self.cart_item_ids is None) == (self.buy_now is None):
            raise ValueError("Chọn đúng một phạm vi thanh toán: giỏ hàng hoặc mua ngay")
        return self


class CheckoutRequest(CheckoutScope):
    model_config = ConfigDict(extra="forbid")

    recipient_name: str = Field(min_length=2, max_length=150)
    phone: str = Field(min_length=10, max_length=20)
    address: str = Field(min_length=5, max_length=1000)
    payment_method: Literal["cod", "sepay"] = "cod"
    coupon_code: CouponCode | None = None
    redeemed_points: int = Field(default=0, ge=0, lt=10**36, strict=True)

    @field_validator("recipient_name", "address")
    @classmethod
    def validate_text(cls, value, info):
        value = " ".join(value.split())
        minimum = 2 if info.field_name == "recipient_name" else 5
        if "\x00" in value or len(value) < minimum:
            raise ValueError("Thông tin giao hàng không hợp lệ")
        return value

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value):
        result = RegisterRequest.validate_phone(value)
        if result is None:
            raise ValueError("Cần số điện thoại người nhận")
        return result


class CheckoutQuoteRequest(CheckoutScope):
    model_config = ConfigDict(extra='forbid')
    coupon_code: CouponCode | None = None
    redeemed_points: int = Field(default=0, ge=0, lt=10**36, strict=True)


class CheckoutQuoteResponse(BaseModel):
    subtotal_vnd: Decimal
    coupon_discount_vnd: Decimal
    net_merchandise_vnd: Decimal
    points_discount_vnd: Decimal
    shipping_vnd: Decimal
    total_vnd: Decimal
    redeemed_points: int
    earned_points: int
    available_points: int
    max_redeemable_points: int
    max_usable_points: int


class StatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: OrderStatus


class OrderItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: Literal['catalog','custom'] = 'catalog'
    custom_design_id: UUID | None = None
    custom_reference: str | None = None
    product_id: int | None
    sku: str | None
    product_name: str
    quantity: int
    unit_price_vnd: Decimal
    line_total_vnd: Decimal


class OrderSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: Literal['catalog','custom'] = 'catalog'
    custom_design_id: UUID | None = None
    custom_quote: dict | None = None
    confirmed_paid_amount_vnd: Decimal | None = None
    code: str
    user_id: int
    status: OrderStatus
    payment_status: Literal["unpaid", "paid", "refunded"]
    payment_method: Literal["cod", "vnpay", "sepay"]
    subtotal_vnd: Decimal
    shipping_vnd: Decimal
    discount_vnd: Decimal
    coupon_discount_vnd: Decimal
    points_discount_vnd: Decimal
    redeemed_points: int
    earned_points: int
    total_vnd: Decimal
    coupon_id: int | None = None
    coupon_code: str | None = None
    created_at: datetime
    updated_at: datetime


class OrderResponse(OrderSummary):
    custom_design: dict | None = None
    recipient_name: str
    phone: str
    address: str
    items: list[OrderItemResponse]


class OrderPage(BaseModel):
    items: list[OrderSummary]
    page: int
    page_size: int
    total: int


class StaffOrderSummary(OrderSummary):
    # Operational order data only; do not expose the customer's account identifier.
    user_id: int = Field(exclude=True)


class StaffOrderResponse(StaffOrderSummary):
    custom_design: dict | None = None
    recipient_name: str
    phone: str
    address: str
    items: list[OrderItemResponse]


class StaffOrderPage(BaseModel):
    items: list[StaffOrderSummary]
    page: int
    page_size: int
    total: int
