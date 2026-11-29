"""Optional selection preserves legacy whole-cart checkout clients."""
from typing import Annotated

from pydantic import AfterValidator, Field

from app.schemas.cart import PositiveInteger


def unique_ids(ids):
    if len(ids) != len(set(ids)):
        raise ValueError("Cart item IDs must be unique")
    return ids


CartItemIDs = Annotated[list[PositiveInteger], Field(min_length=1), AfterValidator(unique_ids)]
