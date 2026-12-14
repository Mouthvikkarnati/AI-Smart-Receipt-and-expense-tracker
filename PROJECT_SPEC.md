# Project Specification: AI Smart Receipt & Expense Parser

## 1. Project Overview
Build an end-to-end full-stack web application that takes unstructured receipt images (`.jpg`, `.png`, `.webp`) and PDF invoices (`.pdf`), extracts structured expense data using a Multimodal LLM with strict schema validation, stores the records in a local database, and provides an interactive dashboard with analytics and CSV/JSON export.

## 2. Tech Stack & Architecture
* **Language:** Python 3.11+
* **Backend Framework:** FastAPI (REST API with automatic Swagger docs)
* **Frontend UI:** Streamlit (clean, fast interactive dashboard + file uploader) 
* **AI / LLM SDK:** `google-genai` (using `gemini-2.5-flash` for native multimodal image/PDF understanding and structured JSON outputs)
* **Data Validation:** Pydantic v2 (`BaseModel`, `Field`, custom validators)
* **Database:** SQLite via SQLAlchemy (ORM)
* **PDF & Image Processing:** `pymupdf` (`fitz`) or `pdf2image` + `Pillow` (for previewing/converting PDFs if needed)
* **Data Export & Visualization:** `pandas` and `plotly`

## 3. Directory Structure
Create the following modular project structure:

```text
smart-expense-parser/
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI entry point & API routes
│   ├── config.py            # Environment variables & settings (Pydantic BaseSettings)
│   ├── database.py          # SQLite connection & SQLAlchemy session setup
│   ├── models.py            # SQLAlchemy ORM models (Expense, LineItem)
│   ├── schemas.py           # Pydantic schemas for LLM structured output & API responses
│   ├── extractor.py         # Gemini Multimodal extraction logic + retry/validation handling
│   └── utils.py             # File validation, hashing (duplicate detection), image helpers
├── frontend/
│   └── dashboard.py         # Streamlit UI for uploading, reviewing, editing, and exporting
├── tests/
│   ├── test_schemas.py      # Unit tests for Pydantic validation rules
│   └── test_api.py          # FastAPI endpoint tests
├── sample_receipts/         # Folder for sample test images/PDFs
├── .env.example             # Template for GEMINI_API_KEY and DATABASE_URL
├── requirements.txt         # Project dependencies
└── README.md                # Setup instructions, architecture diagram, and resume highlights
```

## 4. Core Features & Functional Requirements

### A. File Ingestion & Duplicate Prevention (`app/utils.py`)
1. Accept `.jpg`, `.jpeg`, `.png`, `.webp`, and `.pdf` files up to **10 MB**.
2. Compute a **SHA-256 hash** of the uploaded file bytes.
3. Check the database before calling the LLM: if the file hash already exists, warn the user to prevent duplicate expense entries and unnecessary API costs.

### B. Strict Pydantic Schemas (`app/schemas.py`)
Define strict schemas to enforce reliable LLM extraction:
1. **`LineItem` Schema:**
   * `item_name: str`
   * `quantity: float` (default `1.0`)
   * `unit_price: float`
   * `total_price: float`
2. **`ReceiptExtraction` Schema:**
   * `merchant_name: str` (Normalized store/vendor name)
   * `transaction_date: str` (Strict `YYYY-MM-DD` format; validate using `@field_validator`)
   * `currency: str` (ISO 4217 code, e.g., `INR`, `USD`, `EUR`)
   * `category: Literal["Food & Dining", "Travel & Transport", "Groceries", "Utilities", "Shopping", "Healthcare", "Software & Subscriptions", "Other"]`
   * `subtotal: Optional[float]`
   * `tax_amount: float` (default `0.0`)
   * `total_amount: float`
   * `payment_method: Optional[str]` (e.g., `UPI`, `Credit Card`, `Cash`, `Unknown`)
   * `line_items: list[LineItem]`
   * `confidence_score: float` (0.0 to 1.0 self-assessed extraction confidence)
3. **Math Consistency Validator:** Add a Pydantic `@model_validator` that checks if `sum(item.total_price) + tax_amount` roughly matches `total_amount` (within a small tolerance) and flags `needs_review: bool = True` if there is a discrepancy.

### C. Multimodal LLM Extraction Engine (`app/extractor.py`)
1. Use the official `google-genai` SDK (`client = genai.Client()`).
2. Pass the uploaded image or PDF bytes directly using `types.Part.from_bytes(data=file_bytes, mime_type=mime_type)`.
3. Enforce **Structured Outputs** by passing `response_mime_type="application/json"` and `response_schema=ReceiptExtraction` in `GenerateContentConfig`.
4. Include a clear system prompt instructing the model to:
   * Extract exact merchant names, dates, taxes, and itemized line items.
   * Categorize the expense accurately into the allowed enum categories.
   * Return `0.0` for missing numeric fields rather than hallucinating numbers.
5. Measure and return `processing_time_ms` for latency tracking.

### D. FastAPI Backend Endpoints (`app/main.py`)
1. `POST /api/extract` — Accepts `UploadFile`, checks duplicate hash, runs Gemini extraction, saves to SQLite, and returns the structured JSON + latency metadata.
2. `POST /api/extract/batch` — Accepts multiple files at once for bulk receipt processing.
3. `GET /api/expenses` — Supports filtering by `category`, `start_date`, `end_date`, and `needs_review`.
4. `PUT /api/expenses/{expense_id}` — Allows users to manually edit/correct extracted fields in the UI.
5. `DELETE /api/expenses/{expense_id}` — Deletes an expense record.
6. `GET /api/export/csv` — Streams a downloadable CSV file of all filtered expenses.

### E. Interactive Frontend Dashboard (`frontend/dashboard.py`)
1. **Upload Tab:**
   * Drag-and-drop single or batch receipt uploader.
   * Side-by-side view: **Original Receipt Preview** on the left, **Editable Extracted JSON/Form** on the right.
   * Visual badge showing `Confidence Score`, `Processing Latency (ms)`, and a warning banner if `needs_review` is `True`.
2. **Analytics & Ledger Tab:**
   * Summary KPI cards: **Total Spend**, **Total Tax Paid**, **Receipt Count**, and **Avg Extraction Latency**.
   * Plotly charts: **Spend by Category (Donut/Bar Chart)** and **Daily/Monthly Spend Trend**.
   * Interactive data table with category/date filters and a **"Download CSV"** button.

## 5. Non-Functional & Engineering Best Practices
* **Error Handling:** Gracefully handle corrupted images, API rate limits (`429`), and Pydantic `ValidationError` exceptions with clear HTTP status codes (`400`, `422`, `502`).
* **Environment Management:** Never hardcode API keys; load `GEMINI_API_KEY` from `.env`.
* **Testing:** Include `pytest` unit tests mocking the Gemini API response to verify Pydantic math validation, date formatting, and duplicate SHA-256 detection.

## 6. Instructions for GitHub Copilot
> **Prompt to paste into Copilot Chat:**
> 
