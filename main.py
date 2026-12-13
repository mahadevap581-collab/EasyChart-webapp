import tempfile
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Security, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr

from config import Config
from modules.explainer import build_report_summary, explain_test_item
from modules.extractor import extract_text_from_file
from modules.parser import parse_lab_report
from supabase_client import get_supabase_client

app = FastAPI(
    title="EasyChart API",
    description="AI-Based Smart Healthcare Report Analyser with FastAPI and Supabase",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5500",
        "http://localhost:5500",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

bearer_scheme = HTTPBearer(auto_error=True)


class AuthRequest(BaseModel):
    email: EmailStr
    password: str


def get_authenticated_user(
    credentials: HTTPAuthorizationCredentials = Security(bearer_scheme),
) -> dict[str, Any]:
    token = (credentials.credentials or "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Missing Bearer token.")

    client = get_supabase_client()
    try:
        user_response = client.auth.get_user(token)
        if not user_response or not user_response.user:
            raise HTTPException(status_code=401, detail="Invalid or expired session token.")
        return {
            "id": str(user_response.user.id),
            "email": user_response.user.email,
            "access_token": token,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Authentication failed: {exc}") from exc


@app.get("/")
def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "project": "EasyChart",
        "backend": "FastAPI + Supabase",
        "disclaimer": (
            "For informational purposes only—this does not diagnose any condition "
            "or replace advice from a qualified healthcare professional."
        ),
    }


@app.post("/auth/register")
def register(payload: AuthRequest) -> dict[str, Any]:
    client = get_supabase_client()
    try:
        res = client.auth.sign_up({"email": payload.email, "password": payload.password})
        return {
            "user_id": str(res.user.id) if res.user else None,
            "email": res.user.email if res.user else payload.email,
            "access_token": res.session.access_token if res.session else None,
            "message": "Registration successful. Check email for confirmation if enabled in Supabase.",
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/auth/login")
def login(payload: AuthRequest) -> dict[str, Any]:
    client = get_supabase_client()
    try:
        res = client.auth.sign_in_with_password(
            {"email": payload.email, "password": payload.password}
        )
        if not res.session or not res.user:
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        return {
            "user_id": str(res.user.id),
            "email": res.user.email,
            "access_token": res.session.access_token,
            "refresh_token": res.session.refresh_token,
            "token_type": "bearer",
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@app.get("/auth/me")
def me(current_user: dict[str, Any] = Depends(get_authenticated_user)) -> dict[str, Any]:
    return {"id": current_user["id"], "email": current_user["email"]}


def _get_user_db(access_token: str):
    db = get_supabase_client()
    try:
        db.postgrest.auth(access_token)
    except Exception:
        pass
    return db


def _extract_missing_column(exc: Exception) -> str | None:
    msg = str(exc)
    # PostgREST PGRST204: "Could not find the 'xyz' column of 'table' in the schema cache"
    import re

    m = re.search(r"find the '([^']+)' column", msg)
    if m:
        return m.group(1)
    m2 = re.search(r'column "([^"]+)" of relation', msg)
    if m2:
        return m2.group(1)
    return None


def _insert_with_column_fallback(db, table_name: str, payload: dict[str, Any] | list[dict[str, Any]]):
    rows = [dict(payload)] if isinstance(payload, dict) else [dict(r) for r in payload]
    if not rows:
        return []
    for _ in range(6):
        try:
            res = db.table(table_name).insert(rows[0] if isinstance(payload, dict) else rows).execute()
            return res.data or []
        except Exception as exc:
            missing_col = _extract_missing_column(exc)
            if missing_col and any(missing_col in r for r in rows):
                for r in rows:
                    r.pop(missing_col, None)
                continue
            raise
    return []


@app.post("/reports/upload")
async def upload_report(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    current_user: dict[str, Any] = Depends(get_authenticated_user),
) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(content) > Config.MAX_CONTENT_LENGTH:
        raise HTTPException(status_code=413, detail="File exceeds maximum allowed size (10 MB).")

    suffix = Path(file.filename or "report.pdf").suffix or ".pdf"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)

    try:
        raw_text = extract_text_from_file(str(tmp_path)).replace("\x00", "")
        parsed_items = parse_lab_report(raw_text) or []

        enriched_items = []
        for item in parsed_items:
            row = dict(item)
            row["explanation"] = explain_test_item(row)
            enriched_items.append(row)

        summary = build_report_summary(enriched_items)
        if title and title.strip():
            summary["title"] = title.strip()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to analyse report: {exc}") from exc
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    db = _get_user_db(current_user["access_token"])

    report_payload = {
        "user_id": current_user["id"],
        "filename": file.filename or "uploaded_report",
        "raw_text": raw_text,
        "summary_json": summary,
    }
    try:
        inserted_reports = _insert_with_column_fallback(db, "reports", report_payload)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to save report in Supabase: {exc}") from exc

    if not inserted_reports:
        raise HTTPException(status_code=500, detail="Failed to save report in Supabase.")

    created_report = inserted_reports[0]
    report_id = created_report["id"]

    db_rows = []
    for row in enriched_items:
        db_rows.append(
            {
                "report_id": report_id,
                "user_id": current_user["id"],
                "test_name": row.get("test_name"),
                "canonical_test": row.get("canonical_test"),
                "value_num": row.get("value_num"),
                "value_raw": row.get("value_raw"),
                "unit": row.get("unit"),
                "ref_low": row.get("ref_low"),
                "ref_high": row.get("ref_high"),
                "ref_raw": row.get("ref_raw"),
                "range_status": row.get("range_status"),
                "needs_review": int(row.get("needs_review") or 0),
                "explanation_json": row.get("explanation"),
            }
        )

    if db_rows:
        try:
            _insert_with_column_fallback(db, "lab_test_items", db_rows)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Report saved, but failed to save test items in Supabase: {exc}") from exc

    return {
        "report": created_report,
        "summary": summary,
        "test_items": enriched_items,
    }


@app.get("/reports")
def list_reports(
    current_user: dict[str, Any] = Depends(get_authenticated_user),
) -> dict[str, Any]:
    db = _get_user_db(current_user["access_token"])
    try:
        res = (
            db.table("reports")
            .select("id, filename, summary_json, created_at")
            .eq("user_id", current_user["id"])
            .order("created_at", desc=True)
            .execute()
        )
        return {"reports": res.data or []}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch reports from Supabase: {exc}") from exc


@app.get("/reports/{report_id}")
def get_report_detail(
    report_id: str,
    current_user: dict[str, Any] = Depends(get_authenticated_user),
) -> dict[str, Any]:
    db = _get_user_db(current_user["access_token"])
    try:
        report_res = (
            db.table("reports")
            .select("*")
            .eq("id", report_id)
            .eq("user_id", current_user["id"])
            .limit(1)
            .execute()
        )
        if not report_res.data:
            raise HTTPException(status_code=404, detail="Report not found.")

        items_res = (
            db.table("lab_test_items")
            .select("*")
            .eq("report_id", report_id)
            .eq("user_id", current_user["id"])
            .execute()
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch report details from Supabase: {exc}") from exc

    return {
        "report": report_res.data[0],
        "test_items": items_res.data or [],
    }