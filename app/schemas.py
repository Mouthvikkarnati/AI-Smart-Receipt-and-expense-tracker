import re
from collections.abc import Sequence
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ExpenseCategory = Literal[
    "Food & Dining",
    "Travel & Transport",
    "Groceries",
    "Utilities",
    "Shopping",
    "Healthcare",
    "Software & Subscriptions",
    "Other",
]

MATH_TOLERANCE: float = 0.05
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")


def parse_iso_date(value: str) -> str:
    """Validate a strict YYYY-MM-DD string and return it unchanged."""
    if not _DATE_PATTERN.match(value):
        raise ValueError("transaction_date must be in YYYY-MM-DD format")
    date.fromisoformat(value)
    return value


def normalize_currency(value: str) -> str:
    """Normalize an ISO 4217 code to upper case and check its shape."""
    code = value.strip().upper()
    if not _CURRENCY_PATTERN.match(code):
        raise ValueError("currency must be a 3-letter ISO 4217 code")
    return code


def has_math_discrepancy(
    line_item_totals: Sequence[float],
    tax_amount: float,
    total_amount: float,
    tolerance: float = MATH_TOLERANCE,
) -> bool:
    """Return True when a receipt's figures do not reconcile and need human review.

    A receipt with no line items cannot be cross-checked, so it is not flagged here.
    A non-positive total is always flagged.
    """
    if total_amount <= 0:
        return True
    if not line_item_totals:
        return False
    return abs(sum(line_item_totals) + tax_amount - total_amount) > tolerance


class LineItem(BaseModel):
    """A single itemized line from a receipt, as produced by the LLM."""

    model_config = ConfigDict(extra="ignore")

    item_name: str
    quantity: float = 1.0
    unit_price: float
    total_price: float


class ReceiptExtraction(BaseModel):
    """Structured output requested from Gemini for a receipt or invoice.

    `needs_review` is derived from the math check, so the model's own value is
    overwritten by `_flag_math_discrepancy`.
    """

    model_config = ConfigDict(extra="ignore")

    merchant_name: str
    transaction_date: str = Field(description="Date in strict YYYY-MM-DD format")
    currency: str = Field(description="ISO 4217 code, e.g. INR, USD, EUR")
    category: ExpenseCategory
    subtotal: Optional[float] = None
    tax_amount: float = 0.0
    total_amount: float
    payment_method: Optional[str] = None
    line_items: list[LineItem] = Field(default_factory=list)
    confidence_score: float = Field(description="Self-assessed confidence from 0.0 to 1.0")
    needs_review: bool = False

    @field_validator("transaction_date")
    @classmethod
    def _check_date(cls, value: str) -> str:
        return parse_iso_date(value)

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: str) -> str:
        return normalize_currency(value)

    @field_validator("confidence_score")
    @classmethod
    def _check_confidence(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("confidence_score must be between 0.0 and 1.0")
        return value

    @model_validator(mode="after")
    def _flag_math_discrepancy(self) -> "ReceiptExtraction":
        self.needs_review = self.needs_review or has_math_discrepancy(
            [item.total_price for item in self.line_items],
            self.tax_amount,
            self.total_amount,
        )
        return self


class LineItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    item_name: str
    quantity: float
    unit_price: float
    total_price: float


class ExpenseRead(BaseModel):
    """API representation of a stored expense."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    original_filename: str
    file_hash: str
    mime_type: str
    merchant_name: str
    transaction_date: date
    currency: str
    category: ExpenseCategory
    subtotal: Optional[float]
    tax_amount: float
    total_amount: float
    payment_method: Optional[str]
    confidence_score: float
    needs_review: bool
    processing_time_ms: float
    created_at: datetime
    updated_at: datetime
    line_items: list[LineItemRead]


class ExpenseUpdate(BaseModel):
    """Partial update payload for a manually corrected expense."""

    model_config = ConfigDict(extra="forbid")

    merchant_name: Optional[str] = None
    transaction_date: Optional[str] = None
    currency: Optional[str] = None
    category: Optional[ExpenseCategory] = None
    subtotal: Optional[float] = None
    tax_amount: Optional[float] = None
    total_amount: Optional[float] = None
    payment_method: Optional[str] = None
    line_items: Optional[list[LineItem]] = None
    needs_review: Optional[bool] = None

    @field_validator("transaction_date")
    @classmethod
    def _check_date(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else parse_iso_date(value)

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else normalize_currency(value)


class BatchItemResult(BaseModel):
    """Outcome of processing one file within a batch upload."""

    filename: str
    status: Literal["created", "duplicate", "error"]
    http_status: int
    error: Optional[str] = None
    expense: Optional[ExpenseRead] = None
    existing_expense_id: Optional[int] = None


class BatchExtractionResponse(BaseModel):
    results: list[BatchItemResult]
