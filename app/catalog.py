"""Service catalog of the demo business (a hair studio) and its opening hours.

The intake service is the source of truth for availability: the agent shows this list,
but a request is only accepted if the service is available here at submit time.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import time
from zoneinfo import ZoneInfo

BUSINESS_NAME = "Lumen Hair Studio"
TZ = ZoneInfo(os.environ.get("BUSINESS_TZ", "America/Los_Angeles"))
OPEN, CLOSE = time(10, 0), time(20, 0)
OPEN_DAYS = {0, 1, 2, 3, 4, 5}  # Mon–Sat
MIN_LEAD_MINUTES = 60
MAX_DAYS_AHEAD = 60


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    minutes: int
    price_usd: int
    available: bool = True
    unavailable_reason: str = ""

    def public(self) -> dict:
        d = {"id": self.id, "name": self.name, "duration_minutes": self.minutes,
             "price_usd": self.price_usd, "available": self.available}
        if not self.available:
            d["unavailable_reason"] = self.unavailable_reason
        return d


SERVICES: dict[str, Service] = {s.id: s for s in (
    Service("womens_haircut", "Women's haircut", 60, 65),
    Service("mens_haircut", "Men's haircut", 30, 40),
    Service("hair_coloring", "Hair coloring", 120, 140),
    Service("blowout", "Blow-dry and styling", 45, 50),
    Service("keratin_treatment", "Keratin treatment", 150, 220, available=False,
            unavailable_reason="Our keratin specialist is away; bookings reopen next month."),
)}


def alternatives(exclude: str) -> list[dict]:
    return [s.public() for s in SERVICES.values() if s.available and s.id != exclude]
