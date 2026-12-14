from fastapi.testclient import TestClient
from google.genai import errors

from tests.helpers import FakeClient, make_pdf_bytes, make_png_bytes, receipt_json


def upload(client: TestClient, name: str, data: bytes, content_type: str = "image/png") -> object:
    return client.post("/api/extract", files={"file": (name, data, content_type)})


def create_expense(client: TestClient, fake_client: FakeClient, name: str = "r.png", **overrides: object) -> dict:
    fake_client.models.queue = [receipt_json(**overrides)]
    response = upload(client, name, make_png_bytes())
    assert response.status_code == 201, response.text
    return response.json()


def test_extract_creates_expense_and_persists_line_items(client: TestClient, fake_client: FakeClient) -> None:
    body = create_expense(client, fake_client)

    assert body["merchant_name"] == "Corner Cafe"
    assert body["currency"] == "USD"
    assert len(body["line_items"]) == 2
    assert client.get(f"/api/expenses/{body['id']}").json()["id"] == body["id"]


def test_duplicate_file_returns_409_without_second_llm_call(client: TestClient, fake_client: FakeClient) -> None:
    first = create_expense(client, fake_client)
    png = make_png_bytes()

    response = upload(client, "again.png", png)

    assert response.status_code == 409
    assert response.json()["existing_expense_id"] == first["id"]
    assert len(fake_client.models.calls) == 1


def test_unsupported_extension_returns_400(client: TestClient, fake_client: FakeClient) -> None:
    response = upload(client, "notes.txt", b"hello", "text/plain")

    assert response.status_code == 400
    assert fake_client.models.calls == []


def test_corrupt_png_returns_400(client: TestClient, fake_client: FakeClient) -> None:
    response = upload(client, "broken.png", b"\x89PNG\r\n\x1a\n" + b"garbage")

    assert response.status_code == 400
    assert fake_client.models.calls == []


def test_oversized_upload_returns_413(client: TestClient, fake_client: FakeClient, monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(type(get_settings()), "max_upload_bytes", property(lambda _self: 10))

    response = upload(client, "big.pdf", make_pdf_bytes(), "application/pdf")

    assert response.status_code == 413


def test_rate_limit_from_gemini_returns_429(client: TestClient, fake_client: FakeClient) -> None:
    fake_client.models.queue = [
        errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}})
    ]

    response = upload(client, "r.png", make_png_bytes())

    assert response.status_code == 429


def test_list_filters_by_category_and_review_flag(client: TestClient, fake_client: FakeClient) -> None:
    create_expense(client, fake_client, name="a.png", category="Groceries")
    fake_client.models.queue = [receipt_json(category="Travel & Transport", total_amount=99.0)]
    upload(client, "b.pdf", make_pdf_bytes(), "application/pdf")

    groceries = client.get("/api/expenses", params={"category": "Groceries"}).json()
    flagged = client.get("/api/expenses", params={"needs_review": "true"}).json()

    assert [row["category"] for row in groceries] == ["Groceries"]
    assert [row["needs_review"] for row in flagged] == [True]


def test_list_rejects_inverted_date_range(client: TestClient) -> None:
    response = client.get("/api/expenses", params={"start_date": "2024-06-01", "end_date": "2024-01-01"})

    assert response.status_code == 422


def test_update_recalculates_review_flag_from_math(client: TestClient, fake_client: FakeClient) -> None:
    created = create_expense(client, fake_client, total_amount=50.0)
    assert created["needs_review"] is True

    response = client.put(f"/api/expenses/{created['id']}", json={"total_amount": 11.0})

    assert response.status_code == 200
    assert response.json()["needs_review"] is False


def test_update_missing_expense_returns_404(client: TestClient) -> None:
    assert client.put("/api/expenses/999", json={"merchant_name": "X"}).status_code == 404


def test_delete_removes_expense(client: TestClient, fake_client: FakeClient) -> None:
    created = create_expense(client, fake_client)

    assert client.delete(f"/api/expenses/{created['id']}").status_code == 204
    assert client.get(f"/api/expenses/{created['id']}").status_code == 404


def test_batch_reports_per_file_status(client: TestClient, fake_client: FakeClient) -> None:
    png = make_png_bytes()
    fake_client.models.queue = [receipt_json()]
    files = [
        ("files", ("ok.png", png, "image/png")),
        ("files", ("bad.txt", b"nope", "text/plain")),
    ]

    response = client.post("/api/extract/batch", files=files)

    assert response.status_code == 200
    statuses = [item["status"] for item in response.json()["results"]]
    assert statuses == ["created", "error"]


def test_csv_export_includes_header_when_empty(client: TestClient) -> None:
    response = client.get("/api/export/csv")

    assert response.status_code == 200
    assert response.text.splitlines()[0].startswith("id,transaction_date,merchant_name")


def test_json_export_applies_filters(client: TestClient, fake_client: FakeClient) -> None:
    create_expense(client, fake_client, name="a.png", category="Groceries")
    fake_client.models.queue = [receipt_json(category="Travel & Transport")]
    upload(client, "b.pdf", make_pdf_bytes(), "application/pdf")

    response = client.get("/api/export/json", params={"category": "Groceries"})

    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="expenses.json"'
    assert [row["category"] for row in response.json()] == ["Groceries"]


def test_health_reports_ok(client: TestClient) -> None:
    assert client.get("/api/health").json()["status"] == "ok"
