import hashlib
import json
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

MAX_JPY = 10**12
SUMMARY_ITEM_NAME = "レシート合計"
EntryMode = Literal["summary", "items"]
JPY = Annotated[int, Field(strict=True, ge=-MAX_JPY, le=MAX_JPY)]


class ItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=500)
    amount_jpy: JPY
    kind: Literal["product", "adjustment"] = "product"
    category_id: int | None = Field(default=None, strict=True, gt=0)

    @model_validator(mode="after")
    def validate_kind(self):
        if self.kind == "product" and self.amount_jpy < 0:
            raise ValueError("商品金額は0円以上で指定してください")
        if self.kind == "adjustment" and self.category_id is not None:
            raise ValueError("調整明細にカテゴリは指定できません")
        return self


class ReceiptPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    purchase_date: date | None = None
    store_name: str | None = Field(default=None, min_length=1, max_length=200)
    total_jpy: Annotated[int, Field(strict=True, ge=0, le=MAX_JPY)] | None = None
    items: list[ItemInput] | None = Field(default=None, max_length=300)
    entry_mode: EntryMode | None = None
    summary_category_id: int | None = Field(default=None, strict=True, gt=0)
    payer_user_id: int | None = Field(default=None, strict=True, gt=0)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payer_user_id: int | None = Field(default=None, strict=True, gt=0)


class ManualReceiptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: ReceiptPatch
    confirmation: Confirmation | None = None


class DetailDraftItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=500)
    amount_jpy: str = Field(max_length=32)
    kind: Literal["product", "adjustment"]
    category_id: str = Field(max_length=32)


class DetailDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purchase_date: str = Field(max_length=32)
    store_name: str = Field(max_length=200)
    total_jpy: str = Field(max_length=32)
    payer_user_id: str = Field(max_length=32)
    items: list[DetailDraftItem] = Field(max_length=300)


class DetailDraftSave(BaseModel):
    base_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    draft: DetailDraft


class DetailEditView(DetailDraftSave):
    model_config = ConfigDict(from_attributes=True)
    ocr_status: Literal["idle", "pending", "processing", "review", "failed"]
    candidates: list[ItemInput]


class ItemView(ItemInput):
    model_config = ConfigDict(from_attributes=True)
    id: int
    line_no: int


class ReceiptView(BaseModel):
    wallet_mode: Literal["single", "multiple"] = "single"
    month_locked: bool = False
    id: int
    purchase_date: date | None
    store_name: str | None
    total_jpy: int | None
    status: str
    ocr_status: str
    ocr_provider: str | None
    created_by: int
    image_available: bool
    items: list[ItemView]
    entry_mode: EntryMode | None = None
    summary_label: str | None = None
    summary_category_id: int | None = None
    detail_candidates: list[ItemInput] = Field(default_factory=list)
    item_sum_jpy: int
    difference_jpy: int | None
    payer_user_id: int | None

    @computed_field
    @property
    def revision(self) -> str:
        data = self.model_dump(mode="json", exclude={"revision"})
        return hashlib.sha256(
            json.dumps(data, sort_keys=True, ensure_ascii=True).encode()
        ).hexdigest()
