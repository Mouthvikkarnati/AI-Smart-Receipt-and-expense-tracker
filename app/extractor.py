import time
from dataclasses import dataclass
from typing import Final

from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from app.config import Settings
from app.schemas import ReceiptExtraction

SYSTEM_PROMPT: Final[str] = """You extract structured expense data from receipts and invoices.

Rules:
- Copy merchant names exactly as printed, normalized to the store or vendor name.
- Return transaction_date as YYYY-MM-DD. Use the purchase date, not a print date.
- Return currency as an ISO 4217 code (for example INR, USD, EUR).
- Choose the category only from the allowed enum values. Use "Other" when unsure.
- Itemize every line item with quantity, unit_price, and total_price.
- Return 0.0 for any numeric field that is not visible. Never invent numbers.
- Set confidence_score between 0.0 and 1.0 for how certain you are of the extraction.
"""


class ExtractionError(Exception):
    """Base class for all extraction failures."""

    http_status: int = 502


class ExtractionRateLimitError(ExtractionError):
    """The Gemini API rate limit was hit (HTTP 429)."""

    http_status: int = 429


class ExtractionUpstreamError(ExtractionError):
    """The Gemini API failed for a reason other than rate limiting (HTTP 502)."""

    http_status: int = 502


class ExtractionValidationError(ExtractionError):
    """The model kept returning output that fails schema validation (HTTP 422)."""

    http_status: int = 422


@dataclass(frozen=True)
class ExtractionResult:
    extraction: ReceiptExtraction
    processing_time_ms: float


class ReceiptExtractor:
    """Calls Gemini with a receipt file and returns validated structured data."""

    def __init__(self, client: genai.Client, model: str, max_attempts: int) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._client = client
        self._model = model
        self._max_attempts = max_attempts
        self._config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=ReceiptExtraction,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "ReceiptExtractor":
        if not settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not set. Add it to your .env file.")
        http_options = types.HttpOptions(timeout=settings.gemini_timeout_seconds * 1000)
        client = genai.Client(api_key=settings.gemini_api_key, http_options=http_options)
        return cls(client, settings.gemini_model, settings.gemini_max_attempts)

    def extract(self, data: bytes, mime_type: str) -> ExtractionResult:
        """Extract structured data, retrying only when the model output fails validation."""
        started = time.perf_counter()
        contents = [
            types.Part.from_bytes(data=data, mime_type=mime_type),
            "Extract the expense data from this document.",
        ]
        last_error: ValidationError | ValueError | None = None

        for _ in range(self._max_attempts):
            try:
                response = self._client.models.generate_content(
                    model=self._model,
                    contents=contents,
                    config=self._config,
                )
            except errors.APIError as exc:
                raise self._map_api_error(exc) from exc

            try:
                extraction = ReceiptExtraction.model_validate_json(response.text or "")
            except ValueError as exc:
                last_error = exc
                continue

            elapsed_ms = (time.perf_counter() - started) * 1000
            return ExtractionResult(extraction=extraction, processing_time_ms=round(elapsed_ms, 2))

        raise ExtractionValidationError(
            f"Model output failed validation after {self._max_attempts} attempts: {last_error}"
        )

    @staticmethod
    def _map_api_error(exc: errors.APIError) -> ExtractionError:
        if exc.code == 429:
            return ExtractionRateLimitError("Gemini API rate limit reached. Try again shortly.")
        return ExtractionUpstreamError(f"Gemini API request failed: {exc.message}")
