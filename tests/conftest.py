import os
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

os.environ.setdefault("INTAKE_DB", os.path.join(tempfile.mkdtemp(), "import.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from app import catalog  # noqa: E402
from app.main import create_app  # noqa: E402
from app.store import Store  # noqa: E402

API_KEY = "test-key"


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "intake.db"))


@pytest.fixture
def client(store):
    c = TestClient(create_app(store, api_key=API_KEY))
    c.headers.update({"Authorization": f"Bearer {API_KEY}"})
    return c


def next_open_slot(hour: int = 11, days_ahead: int = 2) -> str:
    """A slot inside opening hours, a couple of days from now, in the studio's timezone."""
    d = datetime.now(catalog.TZ).date() + timedelta(days=days_ahead)
    while d.weekday() not in catalog.OPEN_DAYS:
        d += timedelta(days=1)
    return datetime(d.year, d.month, d.day, hour, 0, tzinfo=catalog.TZ).isoformat()


@pytest.fixture
def valid():
    return {"service_id": "womens_haircut", "name": "Maria Lopez", "phone": "+1 (415) 555-0142",
            "email": "maria@example.com", "preferred_time": next_open_slot(), "notes": "First visit"}
