"""Intake service: the external system an Agentplace agent hands booking requests to.

POST /v1/requests   validate, dedupe, store; 201 created / 200 duplicate / 422 invalid / 409 unavailable
GET  /v1/services   the 5 services and whether each is bookable right now
GET  /v1/requests/{id}, GET /v1/requests   read back what was stored (to verify the agent's claims)
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import time
from datetime import datetime

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import catalog
from .store import Store
from .validation import ServiceUnavailable, validate

log = logging.getLogger("intake")
logging.basicConfig(level=logging.INFO, format="%(message)s")


class BookingRequestIn(BaseModel):
    """Everything is optional on purpose: missing fields are reported together, in plain words."""
    model_config = ConfigDict(extra="ignore", json_schema_extra={"example": {
        "service_id": "womens_haircut", "name": "Maria Lopez", "phone": "+1 415 555 0142",
        "email": "maria@example.com", "preferred_time": "2026-12-02T15:00:00-08:00", "notes": "First visit"}})
    service_id: str | None = Field(None, description="One of the ids from GET /v1/services")
    name: str | None = None
    phone: str | None = Field(None, description="Phone with country code. Phone or email is required.")
    email: str | None = None
    preferred_time: str | None = Field(None, description="ISO 8601 with UTC offset")
    notes: str | None = None


def create_app(store: Store | None = None, api_key: str | None = None) -> FastAPI:
    app = FastAPI(title=f"{catalog.BUSINESS_NAME} — request intake", version="1.0.0")
    app.state.store = store or Store()
    app.state.api_key = api_key if api_key is not None else os.environ.get("INTAKE_API_KEY", "")

    def auth(authorization: str = Header("", include_in_schema=False)):
        key = app.state.api_key
        if key and not secrets.compare_digest(authorization, f"Bearer {key}"):
            raise HTTPException(401, detail={"error": "unauthorized", "message": "Missing or wrong API key."})

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        body = exc.detail if isinstance(exc.detail, dict) else {"error": "http_error", "message": str(exc.detail)}
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def bad_body(_: Request, exc: RequestValidationError):
        return JSONResponse({"error": "validation_failed", "message": "The request body must be a JSON object.",
                             "fields": [{"field": "body", "code": "invalid_json", "message": str(exc.errors()[0]["msg"])}]},
                            status_code=422)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/v1/services")
    def services():
        return {"business": catalog.BUSINESS_NAME, "timezone": catalog.TZ.key,
                "hours": f"Mon–Sat {catalog.OPEN:%H:%M}–{catalog.CLOSE:%H:%M}",
                "services": [s.public() for s in catalog.SERVICES.values()]}

    @app.post("/v1/requests", dependencies=[Depends(auth)], status_code=201,
              responses={200: {"description": "Duplicate: the existing request is returned, nothing new is created"},
                         409: {"description": "Service unavailable, or Idempotency-Key reused for a different request"},
                         422: {"description": "Missing or invalid fields, all listed in `fields`"}})
    def submit(body: BookingRequestIn, idempotency_key: str | None = Header(None, max_length=200)):
        t0 = time.perf_counter()
        st: Store = app.state.store
        try:
            req, errs = validate(body.model_dump())
        except ServiceUnavailable as e:
            _log("unavailable", t0, idempotency_key, service=e.service.id)
            return JSONResponse({"error": "service_unavailable", "service_id": e.service.id,
                                 "message": f"{e.service.name} can't be booked right now. {e.service.unavailable_reason}",
                                 "alternatives": catalog.alternatives(e.service.id)}, status_code=409)
        if errs:
            _log("invalid", t0, idempotency_key, fields=[f.field for f in errs])
            return JSONResponse({"error": "validation_failed",
                                 "message": "Some details are missing or invalid. Ask the customer for them and resubmit.",
                                 "fields": [f.__dict__ for f in errs]}, status_code=422)

        fp = req.fingerprint()
        if idempotency_key:
            prior = st.by_key(idempotency_key)
            if prior and prior["fingerprint"] != fp:
                _log("key_reused", t0, idempotency_key)
                return JSONResponse({"error": "idempotency_key_reused",
                                     "message": "This Idempotency-Key was already used for a different request. "
                                                "Use a new key for a new request."}, status_code=409)
        row, created = st.create(req, idempotency_key)
        if not created and idempotency_key and row["idempotency_key"] == idempotency_key and row["fingerprint"] != fp:
            return JSONResponse({"error": "idempotency_key_reused", "message": "Key used for a different request."},
                                status_code=409)
        _log("created" if created else "duplicate", t0, idempotency_key, request_id=row["id"], service=row["service_id"],
             contact=_mask(row["phone"] or row["email"] or ""))
        return JSONResponse(_out(row, duplicate=not created), status_code=201 if created else 200,
                            headers={"Idempotent-Replayed": "false" if created else "true"})

    @app.get("/v1/requests/{request_id}", dependencies=[Depends(auth)])
    def get_one(request_id: str):
        row = app.state.store.get(request_id)
        if not row:
            raise HTTPException(404, detail={"error": "not_found", "message": "No such request."})
        return _out(row, duplicate=False)

    @app.get("/v1/requests", dependencies=[Depends(auth)])
    def recent(limit: int = 20):
        st: Store = app.state.store
        return {"total": st.count(), "requests": [_out(r, duplicate=False) for r in st.recent(min(limit, 100))]}

    return app


def _out(row: dict, duplicate: bool) -> dict:
    s = catalog.SERVICES[row["service_id"]]
    start = datetime.fromisoformat(row["start_utc"])
    return {
        "request_id": row["id"], "status": row["status"], "duplicate": duplicate,
        "service": {"id": s.id, "name": s.name, "duration_minutes": s.minutes},
        "name": row["name"], "phone": row["phone"], "email": row["email"],
        "preferred_time_local": start.astimezone(catalog.TZ).isoformat(), "preferred_time_utc": row["start_utc"],
        "business_timezone": catalog.TZ.key, "created_at": row["created_at"],
        "message": (f"This request was already submitted as {row['id']}. No new request was created."
                    if duplicate else
                    f"Request {row['id']} received. {catalog.BUSINESS_NAME} will confirm the time with the customer."),
    }


def _mask(v: str) -> str:
    return (v[:3] + "***" + v[-2:]) if len(v) > 6 else "***"


def _log(outcome: str, t0: float, key: str | None, **kw):
    log.info(json.dumps({"event": "submit", "outcome": outcome, "ms": round((time.perf_counter() - t0) * 1000, 1),
                         "idem": hashlib.sha256(key.encode()).hexdigest()[:10] if key else None, **kw}))


app = create_app()
