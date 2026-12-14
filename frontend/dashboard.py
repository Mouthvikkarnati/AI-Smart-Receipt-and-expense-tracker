import os
from collections.abc import Mapping
from datetime import date
from typing import Any, Final, Optional

import httpx
import pandas as pd
import plotly.express as px
import pymupdf
import streamlit as st

API_BASE_URL: Final[str] = os.getenv("API_BASE_URL", "http://localhost:8000")
CATEGORIES: Final[list[str]] = [
    "Food & Dining",
    "Travel & Transport",
    "Groceries",
    "Utilities",
    "Shopping",
    "Healthcare",
    "Software & Subscriptions",
    "Other",
]
JsonDict = dict[str, Any]


def api_request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    with httpx.Client(base_url=API_BASE_URL, timeout=120.0) as client:
        return client.request(method, path, **kwargs)


def error_message(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail", response.text)
    except ValueError:
        detail = response.text
    return str(detail)


def fetch_expenses(filters: Mapping[str, Any]) -> list[JsonDict]:
    params = {key: value for key, value in filters.items() if value not in (None, "")}
    response = api_request("GET", "/api/expenses", params=params)
    response.raise_for_status()
    return response.json()


def render_preview(file_bytes: bytes, mime_type: str) -> None:
    """Show the first page of a PDF as an image, or the image itself."""
    if mime_type == "application/pdf":
        with pymupdf.open(stream=file_bytes, filetype="pdf") as document:
            pixmap = document[0].get_pixmap(dpi=110)
            st.image(pixmap.tobytes("png"), caption="Page 1 preview")
    else:
        st.image(file_bytes, caption="Original receipt")


LINE_ITEM_COLUMNS: Final[list[str]] = ["item_name", "quantity", "unit_price", "total_price"]


def line_items_frame(line_items: list[JsonDict]) -> pd.DataFrame:
    return pd.DataFrame(line_items, columns=LINE_ITEM_COLUMNS)


def clean_line_items(frame: pd.DataFrame) -> list[JsonDict]:
    """Turn the edited line-item grid into API payloads, dropping blank rows."""
    frame = frame.fillna({"quantity": 1.0, "unit_price": 0.0, "total_price": 0.0})
    frame = frame[frame["item_name"].fillna("").astype(str).str.strip() != ""]
    return [
        {
            "item_name": str(row["item_name"]).strip(),
            "quantity": float(row["quantity"]),
            "unit_price": float(row["unit_price"]),
            "total_price": float(row["total_price"]),
        }
        for row in frame.to_dict("records")
    ]


def render_review_form(expense: JsonDict) -> None:
    """Editable form for correcting an extracted expense, including its line items."""
    expense_id = expense["id"]
    with st.form(key=f"review_{expense_id}"):
        merchant = st.text_input("Merchant", value=expense["merchant_name"])
        left, right = st.columns(2)
        txn_date = left.date_input("Date", value=date.fromisoformat(expense["transaction_date"]))
        currency = right.text_input("Currency", value=expense["currency"])
        category = st.selectbox(
            "Category",
            CATEGORIES,
            index=CATEGORIES.index(expense["category"]) if expense["category"] in CATEGORIES else 0,
        )
        subtotal = st.number_input("Subtotal", value=float(expense["subtotal"] or 0.0), min_value=0.0)
        tax = st.number_input("Tax", value=float(expense["tax_amount"]), min_value=0.0)
        total = st.number_input("Total", value=float(expense["total_amount"]), min_value=0.0)
        payment = st.text_input("Payment method", value=expense["payment_method"] or "")
        needs_review = st.checkbox("Needs review", value=bool(expense["needs_review"]))
        st.caption("Line items (add, edit, or delete rows)")
        items_frame = st.data_editor(
            line_items_frame(expense["line_items"]),
            num_rows="dynamic",
            hide_index=True,
            width="stretch",
            key=f"items_{expense_id}",
        )
        submitted = st.form_submit_button("Save changes", type="primary")

    if submitted:
        payload: JsonDict = {
            "merchant_name": merchant,
            "transaction_date": txn_date.isoformat(),
            "currency": currency,
            "category": category,
            "subtotal": subtotal,
            "tax_amount": tax,
            "total_amount": total,
            "payment_method": payment or None,
            "needs_review": needs_review,
            "line_items": clean_line_items(items_frame),
        }
        response = api_request("PUT", f"/api/expenses/{expense_id}", json=payload)
        if response.is_success:
            st.session_state["current_expense"] = response.json()
            st.success("Saved.")
        else:
            st.error(error_message(response))


def render_single_upload() -> None:
    uploaded = st.file_uploader("Receipt or invoice", type=["jpg", "jpeg", "png", "webp", "pdf"], key="single")
    if uploaded is None:
        return

    file_bytes = uploaded.getvalue()
    file_key = f"{uploaded.name}:{len(file_bytes)}"
    if st.button("Extract with Gemini", type="primary"):
        with st.spinner("Extracting..."):
            response = api_request(
                "POST",
                "/api/extract",
                files={"file": (uploaded.name, file_bytes, uploaded.type or "application/octet-stream")},
            )
        if response.status_code == 201:
            st.session_state["current_expense"] = response.json()
            st.session_state["current_file"] = file_key
            st.session_state["current_mime"] = uploaded.type
        elif response.status_code == 409:
            existing_id = response.json().get("existing_expense_id")
            st.warning(f"Duplicate: this file was already processed as expense #{existing_id}. Nothing was sent to Gemini.")
        else:
            st.error(f"{response.status_code}: {error_message(response)}")

    current: Optional[JsonDict] = st.session_state.get("current_expense")
    if current is None or st.session_state.get("current_file") != file_key:
        return

    preview_col, form_col = st.columns([1, 1])
    with preview_col:
        render_preview(file_bytes, st.session_state.get("current_mime") or uploaded.type or "image/png")
    with form_col:
        confidence_col, latency_col = st.columns(2)
        confidence_col.metric("Confidence", f"{current['confidence_score']:.0%}")
        latency_col.metric("Extraction latency", f"{current['processing_time_ms']:,.0f} ms")
        if current["needs_review"]:
            st.warning("Flagged for review: the totals do not reconcile or confidence is low.")
        render_review_form(current)


def render_batch_upload() -> None:
    files = st.file_uploader(
        "Batch of receipts (up to 20)",
        type=["jpg", "jpeg", "png", "webp", "pdf"],
        accept_multiple_files=True,
        key="batch",
    )
    if not files or not st.button("Process batch", type="primary"):
        return

    multipart = [("files", (f.name, f.getvalue(), f.type or "application/octet-stream")) for f in files]
    with st.spinner("Processing batch..."):
        response = api_request("POST", "/api/extract/batch", files=multipart)
    if not response.is_success:
        st.error(error_message(response))
        return

    rows = [
        {
            "file": item["filename"],
            "status": item["status"],
            "http": item["http_status"],
            "merchant": item["expense"]["merchant_name"] if item.get("expense") else None,
            "total": item["expense"]["total_amount"] if item.get("expense") else None,
            "detail": item.get("error"),
        }
        for item in response.json()["results"]
    ]
    st.dataframe(pd.DataFrame(rows))


def sidebar_filters() -> JsonDict:
    st.sidebar.header("Filters")
    start = st.sidebar.date_input("From", value=None)
    end = st.sidebar.date_input("To", value=None)
    category = st.sidebar.selectbox("Category", ["All", *CATEGORIES])
    review_only = st.sidebar.checkbox("Needs review only")
    return {
        "start_date": start.isoformat() if isinstance(start, date) else None,
        "end_date": end.isoformat() if isinstance(end, date) else None,
        "category": None if category == "All" else category,
        "needs_review": True if review_only else None,
    }


def render_analytics() -> None:
    filters = sidebar_filters()
    try:
        expenses = fetch_expenses(filters)
    except httpx.HTTPError as exc:
        st.error(f"Could not reach the API at {API_BASE_URL}: {exc}")
        return

    if not expenses:
        st.info("No expenses match these filters yet.")
        return

    frame = pd.DataFrame(expenses)
    frame["transaction_date"] = pd.to_datetime(frame["transaction_date"])
    currencies = sorted(frame["currency"].unique())
    if len(currencies) > 1:
        st.warning(f"Totals mix currencies ({', '.join(currencies)}). Figures are summed without conversion.")

    kpi_spend, kpi_tax, kpi_count, kpi_latency, kpi_review = st.columns(5)
    kpi_spend.metric("Total spend", f"{frame['total_amount'].sum():,.2f}")
    kpi_tax.metric("Total tax", f"{frame['tax_amount'].sum():,.2f}")
    kpi_count.metric("Receipts", len(frame))
    kpi_latency.metric("Avg extraction latency", f"{frame['processing_time_ms'].mean():,.0f} ms")
    kpi_review.metric("Needs review", int(frame["needs_review"].sum()))

    by_category = frame.groupby("category", as_index=False)["total_amount"].sum()
    donut_col, daily_col = st.columns(2)
    donut_col.plotly_chart(
        px.pie(by_category, names="category", values="total_amount", hole=0.45, title="Spend by category"),
        width="stretch",
    )
    daily = frame.groupby("transaction_date", as_index=False)["total_amount"].sum()
    daily_col.plotly_chart(
        px.bar(daily, x="transaction_date", y="total_amount", title="Daily spend"),
        width="stretch",
    )
    frame["month"] = frame["transaction_date"].dt.to_period("M").dt.to_timestamp()
    monthly = frame.groupby("month", as_index=False)["total_amount"].sum()
    st.plotly_chart(
        px.line(monthly, x="month", y="total_amount", markers=True, title="Monthly spend trend"),
        width="stretch",
    )

    st.dataframe(
        frame[
            ["id", "transaction_date", "merchant_name", "category", "currency", "total_amount", "needs_review"]
        ],
        width="stretch",
        hide_index=True,
    )

    labels = {
        f"#{e['id']} · {e['merchant_name']} · {e['transaction_date']} · {e['total_amount']:.2f} {e['currency']}": e["id"]
        for e in expenses
    }
    selected_label = st.selectbox("Expense to delete", list(labels))
    if st.button("Delete selected expense"):
        expense_id = labels[selected_label]
        response = api_request("DELETE", f"/api/expenses/{expense_id}")
        if response.status_code == 204:
            st.rerun()
        else:
            st.error(error_message(response))

    export_params = {key: value for key, value in filters.items() if value}
    csv_col, json_col = st.columns(2)
    csv_response = api_request("GET", "/api/export/csv", params=export_params)
    if csv_response.is_success:
        csv_col.download_button("Download CSV", csv_response.content, file_name="expenses.csv", mime="text/csv")
    json_response = api_request("GET", "/api/export/json", params=export_params)
    if json_response.is_success:
        json_col.download_button(
            "Download JSON", json_response.content, file_name="expenses.json", mime="application/json"
        )


def main() -> None:
    st.set_page_config(page_title="Smart Expense Parser", layout="wide")
    st.title("AI Smart Receipt & Expense Parser")
    upload_tab, analytics_tab = st.tabs(["Upload & Review", "Analytics & Ledger"])
    with upload_tab:
        single_tab, batch_tab = st.tabs(["Single receipt", "Batch"])
        with single_tab:
            render_single_upload()
        with batch_tab:
            render_batch_upload()
    with analytics_tab:
        render_analytics()


if __name__ == "__main__":
    main()
