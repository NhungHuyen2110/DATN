"""Flat nationwide shipping, based on merchandise before discounts.

Process settings override the shipping-only fallback file. The fallback supports
existing containers without recreation and survives an ordinary restart.
"""

from decimal import Decimal
import os
from pathlib import Path

from dotenv import dotenv_values


def shipping_policy():
    path = Path(os.getenv("SHIPPING_CONFIG_FILE", "/srv/backend/.shipping.env"))
    fallback = dotenv_values(path, interpolate=False) if path.is_file() else {}
    raw_fee = os.getenv("SHIPPING_FLAT_VND") or fallback.get("SHIPPING_FLAT_VND") or "30000"
    raw_free_from = os.getenv("SHIPPING_FREE_FROM_VND") or fallback.get("SHIPPING_FREE_FROM_VND") or "2000000"
    try:
        fee = Decimal(raw_fee)
        free_from = Decimal(raw_free_from)
        if not fee.is_finite() or not free_from.is_finite() or fee < 0 or free_from < 0:
            raise ValueError("Invalid shipping policy")
        if fee != fee.to_integral_value() or free_from != free_from.to_integral_value():
            raise ValueError("VND fee must be an integer")
        if fee > 1000000 or free_from > 1000000000000:
            raise ValueError("Shipping policy exceeds allowed limits")
    except (ValueError, ArithmeticError):
        raise ValueError("Invalid SHIPPING_FLAT_VND or SHIPPING_FREE_FROM_VND") from None
    return fee, free_from


def calculate_shipping(subtotal):
    fee, free_from = shipping_policy()
    return Decimal("0.00") if subtotal >= free_from else fee


def public_shipping_policy():
    fee, free_from = shipping_policy()
    return {"flat_fee_vnd": str(fee), "free_from_vnd": str(free_from)}
