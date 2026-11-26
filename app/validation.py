"""Turns the agent's raw payload into a clean request, or a list of field errors.

All problems are reported at once, each with a field name and a sentence the agent can
relay to the customer, so one follow-up question can fix everything that is missing.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import catalog

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


@dataclass
class FieldError:
    field: str
    code: str
    message: str


@dataclass
class CleanRequest:
    service_id: str
    name: str
    phone: str | None
    email: str | None
    start_utc: datetime
    notes: str

    @property
    def contact_key(self) -> str:
        return self.phone or (self.email or "")

    def fingerprint(self) -> str:
        """Same customer + service + slot = same request, whatever key the agent sends."""
        raw = "|".join([self.service_id, self.contact_key, self.start_utc.strftime("%Y-%m-%dT%H:%M")])
        return hashlib.sha256(raw.encode()).hexdigest()


class ServiceUnavailable(Exception):
    def __init__(self, service: catalog.Service):
        self.service = service


def _phone(v: str) -> str | None:
    digits = re.sub(r"[^\d]", "", v)
    if not 7 <= len(digits) <= 15:
        return None
    return "+" + digits


def validate(payload: dict, now: datetime | None = None) -> tuple[CleanRequest | None, list[FieldError]]:
    now = now or datetime.now(timezone.utc)
    errs: list[FieldError] = []
    s = lambda k: (payload.get(k) or "").strip() if isinstance(payload.get(k), str) else ""  # noqa: E731

    service_id = s("service_id")
    service = catalog.SERVICES.get(service_id)
    if not service_id:
        errs.append(FieldError("service_id", "missing", "Which service would you like? Choose one of the listed services."))
    elif not service:
        errs.append(FieldError("service_id", "unknown_service",
                               f"Unknown service '{service_id}'. Valid ids: {', '.join(catalog.SERVICES)}."))

    name = s("name")
    if not name:
        errs.append(FieldError("name", "missing", "What name should the booking be under?"))
    elif len(name) < 2 or len(name) > 80:
        errs.append(FieldError("name", "invalid", "The name should be between 2 and 80 characters."))

    phone_raw, email = s("phone"), s("email").lower()
    phone = _phone(phone_raw) if phone_raw else None
    if phone_raw and not phone:
        errs.append(FieldError("phone", "invalid", "That phone number doesn't look complete. Please include the country code."))
    if email and not EMAIL.match(email):
        errs.append(FieldError("email", "invalid", "That email address doesn't look right."))
        email = ""
    if not phone_raw and not s("email"):
        errs.append(FieldError("contact", "missing", "How can the studio reach you? A phone number or an email is needed."))

    start_utc = None
    when = s("preferred_time")
    if not when:
        errs.append(FieldError("preferred_time", "missing", "What day and time would you prefer?"))
    else:
        try:
            dt = datetime.fromisoformat(when)
        except ValueError:
            dt = None
            errs.append(FieldError("preferred_time", "invalid", "Use an ISO 8601 date and time, e.g. 2026-12-02T15:00:00-08:00."))
        if dt is not None and dt.tzinfo is None:
            errs.append(FieldError("preferred_time", "missing_timezone",
                                   f"Include a UTC offset. The studio is in {catalog.TZ.key}."))
        elif dt is not None:
            start_utc = dt.astimezone(timezone.utc).replace(second=0, microsecond=0)
            local = start_utc.astimezone(catalog.TZ)
            minutes = service.minutes if service else 30
            end_local = local + timedelta(minutes=minutes)
            if start_utc < now + timedelta(minutes=catalog.MIN_LEAD_MINUTES):
                errs.append(FieldError("preferred_time", "too_soon",
                                       f"Please choose a time at least {catalog.MIN_LEAD_MINUTES} minutes from now."))
            elif start_utc > now + timedelta(days=catalog.MAX_DAYS_AHEAD):
                errs.append(FieldError("preferred_time", "too_far",
                                       f"Bookings open {catalog.MAX_DAYS_AHEAD} days ahead. Please pick an earlier date."))
            elif (local.weekday() not in catalog.OPEN_DAYS or local.time() < catalog.OPEN
                  or end_local.date() != local.date() or end_local.time() > catalog.CLOSE):
                errs.append(FieldError("preferred_time", "outside_hours",
                                       f"The studio is open Mon–Sat {catalog.OPEN:%H:%M}–{catalog.CLOSE:%H:%M} "
                                       f"({catalog.TZ.key}), and this service takes {minutes} minutes."))

    notes = s("notes")
    if len(notes) > 500:
        errs.append(FieldError("notes", "too_long", "Notes should be under 500 characters."))

    if errs:
        return None, errs
    if not service.available:
        raise ServiceUnavailable(service)
    return CleanRequest(service_id, name, phone, email or None, start_utc, notes), []
