from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import Annotated, Optional

import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models, schemas
from app.config import get_settings
from app.database import get_db, init_db
from app.extractor import ExtractionError, ExtractionResult, ReceiptExtractor
from app.schemas import has_math_discrepancy
from app.utils import InvalidUploadError, sha256_hex, validate_upload

MAX_BATCH_FILES = 20
CSV_COLUMNS: list[str] = [
    "id",
    "transaction_date",
    "merchant_name",
    "category",
    "currency",
    "subtotal",
    "tax_amount",
    "total_amount",
    "payment_method",
    "confidence_score",
    "needs_review",
    "processing_time_ms",
    "original_filename",
]


class DuplicateExpenseError(Exception):
    """A file with the same SHA-256 hash has already been processed (HTTP 409)."""

    http_status: int = 409

    def __init__(self, existing_expense_id: int) -> None:
        super().__init__("This file was already processed")
        self.existing_expense_id = existing_expense_id


@lru_cache
def _build_extractor() -> ReceiptExtractor:
    return ReceiptExtractor.from_settings(get_settings())


def get_extractor() -> ReceiptExtractor:
    try:
        return _build_extractor()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@dataclass(frozen=True)
class ExpenseFilters:
    category: Optional[schemas.ExpenseCategory] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    needs_review: Optional[bool] = None


def get_filters(
    category: Annotated[Optional[schemas.ExpenseCategory], Query()] = None,
    start_date: Annotated[Optional[date], Query()] = None,
    end_date: Annotated[Optional[date], Query()] = None,
    needs_review: Annotated[Optional[bool], Query()] = None,
) -> ExpenseFilters:
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="start_date must be on or before end_date")
    return ExpenseFilters(category, start_date, end_date, needs_review)


def apply_filters(statement: Select[tuple[models.Expense]], filters: ExpenseFilters) -> Select[tuple[models.Expense]]:
    if filters.category is not None:
        statement = statement.where(models.Expense.category == filters.category)
    if filters.start_date is not None:
        statement = statement.where(models.Expense.transaction_date >= filters.start_date)
    if filters.end_date is not None:
        statement = statement.where(models.Expense.transaction_date <= filters.end_date)
    if filters.needs_review is not None:
        statement = statement.where(models.Expense.needs_review == filters.needs_review)
    return statement


DbSession = Annotated[Session, Depends(get_db)]
Extractor = Annotated[ReceiptExtractor, Depends(get_extractor)]
Filters = Annotated[ExpenseFilters, Depends(get_filters)]


def _build_expense(filename: str, digest: str, mime_type: str, result: ExtractionResult) -> models.Expense:
    extraction = result.extraction
    return models.Expense(
        file_hash=digest,
        original_filename=filename,
        mime_type=mime_type,
        merchant_name=extraction.merchant_name,
        transaction_date=date.fromisoformat(extraction.transaction_date),
        currency=extraction.currency,
        category=extraction.category,
        subtotal=extraction.subtotal,
        tax_amount=extraction.tax_amount,
        total_amount=extraction.total_amount,
        payment_method=extraction.payment_method,
        confidence_score=extraction.confidence_score,
        needs_review=extraction.needs_review,
        processing_time_ms=result.processing_time_ms,
        line_items=[
            models.LineItem(
                item_name=item.item_name,
                quantity=item.quantity,
                unit_price=item.unit_price,
                total_price=item.total_price,
            )
            for item in extraction.line_items
        ],
    )


def _find_by_hash(db: Session, digest: str) -> Optional[models.Expense]:
    return db.scalar(select(models.Expense).where(models.Expense.file_hash == digest))


def process_upload(upload: UploadFile, db: Session, extractor: ReceiptExtractor) -> models.Expense:
    """Validate, de-duplicate, extract, and persist one uploaded file."""
    settings = get_settings()
    filename = upload.filename or "upload"
    data = upload.file.read(settings.max_upload_bytes + 1)
    mime_type = validate_upload(filename, data, settings.max_upload_bytes)

    digest = sha256_hex(data)
    existing = _find_by_hash(db, digest)
    if existing is not None:
        raise DuplicateExpenseError(existing.id)

    result = extractor.extract(data, mime_type)
    expense = _build_expense(filename, digest, mime_type, result)
    db.add(expense)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        duplicate = _find_by_hash(db, digest)
        if duplicate is None:
            raise
        raise DuplicateExpenseError(duplicate.id) from exc
    db.refresh(expense)
    return expense


def _to_read(expense: models.Expense) -> schemas.ExpenseRead:
    return schemas.ExpenseRead.model_validate(expense)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(
    title="AI Smart Receipt & Expense Parser",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(DuplicateExpenseError)
async def duplicate_handler(_request: Request, exc: DuplicateExpenseError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content={"detail": str(exc), "existing_expense_id": exc.existing_expense_id},
    )


@app.exception_handler(InvalidUploadError)
@app.exception_handler(ExtractionError)
async def error_handler(_request: Request, exc: InvalidUploadError | ExtractionError) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content={"detail": str(exc)})


@app.post("/api/extract", response_model=schemas.ExpenseRead, status_code=status.HTTP_201_CREATED)
def extract_expense(file: Annotated[UploadFile, File()], db: DbSession, extractor: Extractor) -> schemas.ExpenseRead:
    return _to_read(process_upload(file, db, extractor))


@app.post("/api/extract/batch", response_model=schemas.BatchExtractionResponse)
def extract_batch(
    files: Annotated[list[UploadFile], File()],
    db: DbSession,
    extractor: Extractor,
) -> schemas.BatchExtractionResponse:
    if len(files) > MAX_BATCH_FILES:
        raise HTTPException(status_code=400, detail=f"A batch may contain at most {MAX_BATCH_FILES} files")

    results: list[schemas.BatchItemResult] = []
    for upload in files:
        filename = upload.filename or "upload"
        try:
            expense = process_upload(upload, db, extractor)
        except DuplicateExpenseError as exc:
            results.append(
                schemas.BatchItemResult(
                    filename=filename,
                    status="duplicate",
                    http_status=exc.http_status,
                    error=str(exc),
                    existing_expense_id=exc.existing_expense_id,
                )
            )
        except (InvalidUploadError, ExtractionError) as exc:
            results.append(
                schemas.BatchItemResult(
                    filename=filename, status="error", http_status=exc.http_status, error=str(exc)
                )
            )
        else:
            results.append(
                schemas.BatchItemResult(
                    filename=filename,
                    status="created",
                    http_status=status.HTTP_201_CREATED,
                    expense=_to_read(expense),
                )
            )
    return schemas.BatchExtractionResponse(results=results)


@app.get("/api/expenses", response_model=list[schemas.ExpenseRead])
def list_expenses(db: DbSession, filters: Filters) -> list[schemas.ExpenseRead]:
    statement = apply_filters(select(models.Expense), filters).order_by(
        models.Expense.transaction_date.desc(), models.Expense.id.desc()
    )
    return [_to_read(expense) for expense in db.scalars(statement).all()]


@app.get("/api/expenses/{expense_id}", response_model=schemas.ExpenseRead)
def get_expense(expense_id: int, db: DbSession) -> schemas.ExpenseRead:
    return _to_read(_get_or_404(db, expense_id))


@app.put("/api/expenses/{expense_id}", response_model=schemas.ExpenseRead)
def update_expense(expense_id: int, payload: schemas.ExpenseUpdate, db: DbSession) -> schemas.ExpenseRead:
    expense = _get_or_404(db, expense_id)
    provided = payload.model_dump(exclude_unset=True, exclude={"line_items"})

    nullable_fields = {"subtotal", "payment_method"}
    for field_name, value in provided.items():
        if value is None and field_name not in nullable_fields:
            continue
        if field_name == "transaction_date":
            value = date.fromisoformat(value)
        setattr(expense, field_name, value)

    if payload.line_items is not None:
        expense.line_items = [
            models.LineItem(
                item_name=item.item_name,
                quantity=item.quantity,
                unit_price=item.unit_price,
                total_price=item.total_price,
            )
            for item in payload.line_items
        ]

    if payload.needs_review is None:
        expense.needs_review = has_math_discrepancy(
            [item.total_price for item in expense.line_items],
            expense.tax_amount,
            expense.total_amount,
        )

    db.commit()
    db.refresh(expense)
    return _to_read(expense)


@app.delete("/api/expenses/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_expense(expense_id: int, db: DbSession) -> Response:
    db.delete(_get_or_404(db, expense_id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _export_rows(db: Session, filters: ExpenseFilters) -> list[schemas.ExpenseRead]:
    statement = apply_filters(select(models.Expense), filters).order_by(models.Expense.transaction_date)
    return [_to_read(expense) for expense in db.scalars(statement).all()]


@app.get("/api/export/csv")
def export_csv(db: DbSession, filters: Filters) -> StreamingResponse:
    rows = [row.model_dump(include=set(CSV_COLUMNS)) for row in _export_rows(db, filters)]
    frame = pd.DataFrame(rows, columns=CSV_COLUMNS)
    csv_bytes = frame.to_csv(index=False).encode("utf-8")
    return StreamingResponse(
        iter([csv_bytes]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="expenses.csv"'},
    )


@app.get("/api/export/json")
def export_json(db: DbSession, filters: Filters) -> JSONResponse:
    rows = [row.model_dump(mode="json") for row in _export_rows(db, filters)]
    return JSONResponse(content=rows, headers={"Content-Disposition": 'attachment; filename="expenses.json"'})


@app.get("/api/health")
def health() -> dict[str, str | bool]:
    settings = get_settings()
    return {"status": "ok", "gemini_configured": bool(settings.gemini_api_key)}


def _get_or_404(db: Session, expense_id: int) -> models.Expense:
    expense = db.get(models.Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail=f"Expense {expense_id} not found")
    return expense
