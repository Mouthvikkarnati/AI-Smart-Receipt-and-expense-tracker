import io
import json
from types import SimpleNamespace
from typing import Any

import pymupdf
from PIL import Image


class FakeModels:
    """Stands in for `client.models`; replays queued responses and records calls.

    Each queue entry is either a response text or an exception to raise. The last
    entry repeats once the queue is exhausted.
    """

    def __init__(self) -> None:
        self.queue: list[Any] = []
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(text=item)


class FakeClient:
    def __init__(self) -> None:
        self.models = FakeModels()


def receipt_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "merchant_name": "Corner Cafe",
        "transaction_date": "2024-05-01",
        "currency": "usd",
        "category": "Food & Dining",
        "subtotal": 10.0,
        "tax_amount": 1.0,
        "total_amount": 11.0,
        "payment_method": "Credit Card",
        "line_items": [
            {"item_name": "Latte", "quantity": 2, "unit_price": 4.5, "total_price": 9.0},
            {"item_name": "Muffin", "quantity": 1, "unit_price": 1.0, "total_price": 1.0},
        ],
        "confidence_score": 0.92,
    }
    payload.update(overrides)
    return payload


def receipt_json(**overrides: Any) -> str:
    return json.dumps(receipt_payload(**overrides))


def make_png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color="white").save(buffer, format="PNG")
    return buffer.getvalue()


def make_pdf_bytes() -> bytes:
    with pymupdf.open() as document:
        document.new_page()
        return document.tobytes()
