"""The four cases the task asks for, plus the edges around them."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import catalog
from app.main import create_app
from conftest import API_KEY, next_open_slot


def fields(resp):
    return {f["field"]: f["code"] for f in resp.json()["fields"]}


# 1. Successful submission ---------------------------------------------------------------

def test_success_creates_one_request(client, store, valid):
    r = client.post("/v1/requests", json=valid, headers={"Idempotency-Key": "conv-1:turn-7"})
    assert r.status_code == 201
    body = r.json()
    assert body["duplicate"] is False and body["status"] == "received"
    assert body["request_id"].startswith("req_")
    assert body["phone"] == "+14155550142"  # normalized
    assert r.headers["Idempotent-Replayed"] == "false"
    assert store.count() == 1
    assert client.get(f"/v1/requests/{body['request_id']}").json()["name"] == "Maria Lopez"


def test_email_only_contact_is_enough(client, valid):
    valid.pop("phone")
    assert client.post("/v1/requests", json=valid).status_code == 201


# 2. Incomplete data -----------------------------------------------------------------------

def test_incomplete_lists_every_missing_field_at_once(client, store):
    r = client.post("/v1/requests", json={"service_id": "mens_haircut"})
    assert r.status_code == 422
    assert fields(r) == {"name": "missing", "contact": "missing", "preferred_time": "missing"}
    assert all(f["message"] for f in r.json()["fields"])  # a sentence the agent can relay
    assert store.count() == 0


def test_invalid_values(client, valid):
    valid.update(phone="12", email="not-an-email", preferred_time="tomorrow at 3")
    r = client.post("/v1/requests", json=valid)
    assert r.status_code == 422
    assert fields(r) == {"phone": "invalid", "email": "invalid", "preferred_time": "invalid"}


def test_time_without_timezone_is_rejected(client, valid):
    valid["preferred_time"] = next_open_slot()[:19]
    assert fields(client.post("/v1/requests", json=valid)) == {"preferred_time": "missing_timezone"}


def test_time_in_the_past_or_outside_hours(client, valid):
    valid["preferred_time"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    assert fields(client.post("/v1/requests", json=valid)) == {"preferred_time": "too_soon"}
    valid["preferred_time"] = next_open_slot(hour=19)  # 60-minute haircut would end at 20:00 — allowed
    assert client.post("/v1/requests", json=valid).status_code == 201
    valid.update(service_id="hair_coloring", preferred_time=next_open_slot(hour=19))  # 120 min, ends 21:00
    assert fields(client.post("/v1/requests", json=valid)) == {"preferred_time": "outside_hours"}


def test_unknown_service_id(client, valid):
    valid["service_id"] = "massage"
    r = client.post("/v1/requests", json=valid)
    assert fields(r) == {"service_id": "unknown_service"}
    assert "womens_haircut" in r.json()["fields"][0]["message"]


def test_non_json_body(client):
    r = client.post("/v1/requests", content="name=Maria", headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["error"] == "validation_failed"


# 3. Repeated submission -------------------------------------------------------------------

def test_retry_with_same_key_returns_the_same_request(client, store, valid):
    first = client.post("/v1/requests", json=valid, headers={"Idempotency-Key": "k1"}).json()
    r = client.post("/v1/requests", json=valid, headers={"Idempotency-Key": "k1"})
    assert r.status_code == 200
    assert r.json()["request_id"] == first["request_id"] and r.json()["duplicate"] is True
    assert r.headers["Idempotent-Replayed"] == "true"
    assert store.count() == 1


def test_resubmission_with_a_new_key_is_still_a_duplicate(client, store, valid):
    """The model may resend the same booking in a later turn with a fresh key."""
    first = client.post("/v1/requests", json=valid, headers={"Idempotency-Key": "k1"}).json()
    valid["phone"] = "+1 415 555 0142"  # same number, different formatting
    valid["name"] = "maria lopez"
    r = client.post("/v1/requests", json=valid, headers={"Idempotency-Key": "k2"})
    assert r.status_code == 200 and r.json()["request_id"] == first["request_id"]
    assert store.count() == 1


def test_same_key_for_a_different_request_is_refused(client, store, valid):
    client.post("/v1/requests", json=valid, headers={"Idempotency-Key": "k1"})
    valid["service_id"] = "blowout"
    r = client.post("/v1/requests", json=valid, headers={"Idempotency-Key": "k1"})
    assert r.status_code == 409 and r.json()["error"] == "idempotency_key_reused"
    assert store.count() == 1


def test_different_slot_is_a_new_request(client, store, valid):
    client.post("/v1/requests", json=valid)
    valid["preferred_time"] = next_open_slot(hour=14)
    assert client.post("/v1/requests", json=valid).status_code == 201
    assert store.count() == 2


def test_concurrent_retries_create_exactly_one_request(store, valid):
    app = create_app(store, api_key=API_KEY)

    def send(i):
        with TestClient(app) as c:
            return c.post("/v1/requests", json=valid,
                          headers={"Authorization": f"Bearer {API_KEY}", "Idempotency-Key": f"race-{i % 2}"})

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(send, range(16)))
    codes = sorted(r.status_code for r in results)
    assert codes.count(201) == 1 and codes.count(200) == 15
    assert len({r.json()["request_id"] for r in results}) == 1
    assert store.count() == 1


# 4. Unavailable service -------------------------------------------------------------------

def test_unavailable_service_is_refused_with_alternatives(client, store, valid):
    valid["service_id"] = "keratin_treatment"
    r = client.post("/v1/requests", json=valid)
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "service_unavailable" and body["service_id"] == "keratin_treatment"
    assert {a["id"] for a in body["alternatives"]} == {"womens_haircut", "mens_haircut", "hair_coloring", "blowout"}
    assert store.count() == 0


def test_catalog_has_five_services_and_reports_availability(client):
    s = client.get("/v1/services").json()["services"]
    assert len(s) == 5
    assert [x["id"] for x in s if not x["available"]] == ["keratin_treatment"]


# Access ---------------------------------------------------------------------------------

def test_api_key_required(store, valid):
    c = TestClient(create_app(store, api_key=API_KEY))
    assert c.post("/v1/requests", json=valid).status_code == 401
    assert c.post("/v1/requests", json=valid, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/v1/services").status_code == 200  # the catalog is public
    assert catalog.SERVICES  # sanity
