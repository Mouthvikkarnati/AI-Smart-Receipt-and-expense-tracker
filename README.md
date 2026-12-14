# AI Smart Receipt & Expense Parser

Upload a receipt (JPG, PNG, WEBP, or PDF). Gemini extracts the merchant, date, totals, tax, category, and line items into structured data. The data is stored in SQLite and shown in a Streamlit dashboard, where you can review, edit, delete, and export it.

## Features

- Single and batch upload with multimodal extraction through `google-genai` and structured JSON output.
- Validation with Pydantic v2. The app flags receipts whose line items, tax, and total don't add up, and flags low-confidence results for review.
- Duplicate detection by SHA-256 hash (returns HTTP 409).
- Review dashboard with editable fields and line items, KPIs, category and trend charts, and CSV and JSON export.
- Health endpoint, request timeouts, and retries on malformed model output.

## Quickstart

Requires Python 3.11+ and a Gemini API key from [Google AI Studio](https://aistudio.google.com/) (Get API key → Create API key).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# edit .env and set GEMINI_API_KEY
```

Run the API (terminal 1):

```powershell
uvicorn app.main:app --reload --port 8000
```

Run the dashboard (terminal 2):

```powershell
streamlit run frontend\dashboard.py
```

Open the dashboard at http://localhost:8501. The API docs are at http://localhost:8000/docs.

## Configuration

All settings are read from the environment or `.env` (see [.env.example](.env.example)).

| Variable | Default | Purpose |
| --- | --- | --- |
| `GEMINI_API_KEY` | (required) | Gemini API key. Never commit it. |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Model used for extraction. |
| `GEMINI_TIMEOUT_SECONDS` | `60` | Per-request timeout for Gemini calls. |
| `GEMINI_MAX_ATTEMPTS` | `3` | Attempts when the model returns invalid JSON (1–5). |
| `DATABASE_URL` | `sqlite:///./expenses.db` | SQLAlchemy database URL. |
| `API_BASE_URL` | `http://localhost:8000` | Where the dashboard finds the API. |

## Tests

```powershell
pytest
```

Unit and API tests use fakes for Gemini and the database, so they need no network or API key.

## API

| Method | Path | Description |
| --- | --- | --- |
| POST | `/api/extract` | Upload one receipt (201). |
| POST | `/api/extract/batch` | Upload several receipts. |
| GET | `/api/expenses` | List expenses, with filters. |
| GET | `/api/expenses/{id}` | Get one expense. |
| PUT | `/api/expenses/{id}` | Update fields and line items. |
| DELETE | `/api/expenses/{id}` | Delete an expense (204). |
| GET | `/api/export/csv` | Export as CSV. |
| GET | `/api/export/json` | Export as JSON. |
| GET | `/api/health` | Liveness and Gemini configuration status. |

## Project layout

```
app/
  config.py      Settings (pydantic-settings)
  database.py    SQLAlchemy engine and session
  models.py      ORM models
  schemas.py     Pydantic v2 request, response, and extraction models
  extractor.py   Gemini client, prompt, and retry logic
  utils.py       Upload validation and hashing
  main.py        FastAPI routes
frontend/
  dashboard.py   Streamlit dashboard
tests/           pytest suite
sample_receipts/ Synthetic receipt for trying the app
```

## Notes

- The default model was changed from `gemini-2.5-flash` to `gemini-3.5-flash-lite` because Google no longer offers the older model to new users. Set `GEMINI_MODEL` to override it.
- Receipts are sent to the Gemini API. Do not upload sensitive personal documents without reviewing Google's data terms for your API tier.
