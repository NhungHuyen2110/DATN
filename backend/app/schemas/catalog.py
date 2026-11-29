"""Public catalog responses. Decimal is serialized as a JSON string by Pydantic."""

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator, model_serializer
from app.schemas.product_attributes import PublicVerifiedAttribute
from shared.verified_attributes import reviews_enabled


class LookupResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sku: str
    barcode: str
    name: str
    category: LookupResponse
    description: str | None = None
    brand: LookupResponse
    material: LookupResponse
    gemstone: LookupResponse
    collection: LookupResponse
    weight: Decimal
    price_vnd: Decimal = Field(validation_alias="sale_price")
    stock: int
    is_visible: bool = True
    image_url: str | None = None
    verified_attributes: list[PublicVerifiedAttribute] = Field(default_factory=list)

    @model_serializer(mode='wrap')
    def serialize_review_metadata(self, handler):
        values = handler(self)
        from app.services.product_images import public_cover_url
        image_url = public_cover_url(self.id)
        if image_url:
            values['image_url'] = image_url
        else:
            values.pop('image_url', None)
        if not reviews_enabled() or 'verified_attributes' not in self.model_fields_set:
            values.pop('verified_attributes', None)
        return values


class ProductPage(BaseModel):
    items: list[ProductResponse]
    page: int
    page_size: int
    total: int


class ProductVisibilityRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    is_visible: bool = Field(strict=True)


class StockUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_stock: int = Field(strict=True, ge=0, le=2147483647)
    stock: int = Field(strict=True, ge=0, le=2147483647)


class StockResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sku: str
    stock: int


CatalogID = Annotated[int, Field(strict=True, ge=1, le=2147483647)]
CatalogMoney = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2, allow_inf_nan=False)]


class ProductImageResponse(BaseModel):
    product_id: CatalogID
    image_url: str = Field(pattern=r'^/products/[0-9]+/image\?v=[0-9]+$')


class ProductUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000, strict=True)
    weight: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2, allow_inf_nan=False)
    category_id: CatalogID | None = None
    brand_id: CatalogID | None = None
    material_id: CatalogID | None = None
    gemstone_id: CatalogID | None = None
    collection_id: CatalogID | None = None
    sale_price: CatalogMoney | None = None
    expected_sale_price: CatalogMoney | None = None

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("description")
    @classmethod
    def clean_description(cls, value):
        if value is not None and any(ord(char) < 32 and char not in "\n\r\t" for char in value):
            raise ValueError("Description contains invalid control characters")
        return value.strip() if value is not None else value

    @model_validator(mode="after")
    def validate_patch(self):
        fields = self.model_fields_set
        if not fields or fields == {"expected_sale_price"}:
            raise ValueError("Provide at least one editable field")
        if any(getattr(self, field) is None for field in fields):
            raise ValueError("Explicit null values are not allowed")
        if ("sale_price" in fields) != ("expected_sale_price" in fields):
            raise ValueError("sale_price and expected_sale_price must be supplied together")
        return self

class ProductCreateRequest(BaseModel):
    """Validate data for a new jewelry product."""
    model_config = ConfigDict(extra="forbid")
    id: CatalogID
    sku: str = Field(min_length=1, max_length=50)
    barcode: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=255)
    category_id: CatalogID
    brand_id: CatalogID
    material_id: CatalogID
    gemstone_id: CatalogID
    collection_id: CatalogID
    weight: Decimal = Field(
        gt=0,
        max_digits=10,
        decimal_places=2,
        allow_inf_nan=False
    )
    sale_price: CatalogMoney
    wholesale_price: CatalogMoney
    cost_price: CatalogMoney
    stock: int = Field(
        strict=True,
        ge=0,
        le=2147483647
    )
    @field_validator("sku", "barcode", "name", mode="before")
    @classmethod
    def trim_required_text(cls, value):
        return value.strip() if isinstance(value, str) else value
