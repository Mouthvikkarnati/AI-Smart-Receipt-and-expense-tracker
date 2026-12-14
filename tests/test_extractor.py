import pytest
from google.genai import errors

from app.extractor import (
    ExtractionRateLimitError,
    ExtractionUpstreamError,
    ExtractionValidationError,
    ReceiptExtractor,
)
from tests.helpers import FakeClient, receipt_json


def make_extractor(client: FakeClient, max_attempts: int = 3) -> ReceiptExtractor:
    return ReceiptExtractor(client, model="test-model", max_attempts=max_attempts)  # type: ignore[arg-type]


def test_extract_returns_validated_result(fake_client: FakeClient) -> None:
    fake_client.models.queue = [receipt_json()]

    result = make_extractor(fake_client).extract(b"data", "image/png")

    assert result.extraction.merchant_name == "Corner Cafe"
    assert result.extraction.currency == "USD"
    assert len(fake_client.models.calls) == 1


def test_extract_retries_when_model_output_is_invalid(fake_client: FakeClient) -> None:
    fake_client.models.queue = ["not json", receipt_json()]

    result = make_extractor(fake_client).extract(b"data", "image/png")

    assert result.extraction.total_amount == 11.0
    assert len(fake_client.models.calls) == 2


def test_extract_raises_validation_error_after_exhausting_attempts(fake_client: FakeClient) -> None:
    fake_client.models.queue = ["{}"]

    with pytest.raises(ExtractionValidationError) as exc_info:
        make_extractor(fake_client, max_attempts=2).extract(b"data", "image/png")

    assert exc_info.value.http_status == 422
    assert len(fake_client.models.calls) == 2


def test_rate_limit_maps_to_429_without_retry(fake_client: FakeClient) -> None:
    fake_client.models.queue = [
        errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}})
    ]

    with pytest.raises(ExtractionRateLimitError) as exc_info:
        make_extractor(fake_client).extract(b"data", "image/png")

    assert exc_info.value.http_status == 429
    assert len(fake_client.models.calls) == 1


def test_server_error_maps_to_502_without_retry(fake_client: FakeClient) -> None:
    fake_client.models.queue = [
        errors.ServerError(503, {"error": {"code": 503, "message": "unavailable", "status": "UNAVAILABLE"}})
    ]

    with pytest.raises(ExtractionUpstreamError) as exc_info:
        make_extractor(fake_client).extract(b"data", "image/png")

    assert exc_info.value.http_status == 502
    assert len(fake_client.models.calls) == 1


def test_zero_max_attempts_is_rejected(fake_client: FakeClient) -> None:
    with pytest.raises(ValueError):
        make_extractor(fake_client, max_attempts=0)
