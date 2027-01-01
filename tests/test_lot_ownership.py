"""Cloud C1 lot ownership: lots created by an owner are stamped with
that operator; attendants see and act on only their own lots; owner
keys (platform level) see everything, including ownerless legacy lots."""

import secrets

import pytest
from fastapi.testclient import TestClient

import parking_backend.config as config
import parking_backend.database as db
from parking_backend.auth import create_operator, lookup_operator
from parking_backend.main import app


@pytest.fixture(scope="module", autouse=True)
def _db():
    db.init_db()
    db.seed_default_lot()
    yield


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(config, "SIMULATE_MODE", False)
    with TestClient(app) as c:
        yield c


def _operator(role):
    key = create_operator(f"op-{secrets.token_hex(4)}", role=role)
    return key, lookup_operator(key)


def _create_lot_via_api(client, owner_key, name="Owned Lot"):
    lot_id = f"c1-{secrets.token_hex(4)}"
    r = client.post(
        "/api/lots",
        json={"lot_id": lot_id, "name": name, "slot_count": 3},
        headers={"X-API-Key": owner_key},
    )
    assert r.status_code == 200, r.text
    return lot_id


def _booking(bid, lot_id):
    db.add_booking(
        {
            "id": bid,
            "lot_id": lot_id,
            "slot": 1,
            "date": "2030-01-01",
            "time": "09:00",
            "dur": 1,
            "name": "T",
            "phone": "",
            "plate": "X",
            "amount": 50,
            "status": "UPCOMING",
        }
    )


def test_created_lot_is_stamped_with_creator(client):
    owner_key, op = _operator("owner")
    lot_id = _create_lot_via_api(client, owner_key)

    assert db.get_lot(lot_id)["owner_operator_id"] == op["id"]
    r = client.get("/api/lots", headers={"X-API-Key": owner_key})
    mine = [lot for lot in r.json() if lot["id"] == lot_id]
    assert mine and mine[0]["owner_operator_id"] == op["id"]


def test_attendant_sees_only_own_lots(client):
    owner_key, _owner_op = _operator("owner")
    att_key, att_op = _operator("attendant")
    lot_a = _create_lot_via_api(client, owner_key, "Owner A Lot")
    lot_c = f"c1-{secrets.token_hex(4)}"
    db.create_lot(lot_c, "Attendant Lot", 3, owner_operator_id=att_op["id"])

    att_ids = {
        lot["id"]
        for lot in client.get("/api/lots", headers={"X-API-Key": att_key}).json()
    }
    assert att_ids == {lot_c}

    owner_ids = {
        lot["id"]
        for lot in client.get("/api/lots", headers={"X-API-Key": owner_key}).json()
    }
    assert {lot_a, lot_c, "main"} <= owner_ids


def test_attendant_bookings_are_scoped_and_cancel_is_guarded(client):
    owner_key, _owner_op = _operator("owner")
    att_key, att_op = _operator("attendant")
    lot_a = _create_lot_via_api(client, owner_key, "Owner A Lot")
    lot_c = f"c1-{secrets.token_hex(4)}"
    db.create_lot(lot_c, "Attendant Lot", 3, owner_operator_id=att_op["id"])
    _booking("BK-C1A", lot_a)
    _booking("BK-C1C", lot_c)

    rows = client.get("/api/bookings", headers={"X-API-Key": att_key}).json()
    ids = {b["id"] for b in rows}
    assert "BK-C1C" in ids
    assert "BK-C1A" not in ids

    r = client.post("/api/bookings/BK-C1A/cancel", headers={"X-API-Key": att_key})
    assert r.status_code == 403
    assert db.get_booking_by_id("BK-C1A")["status"] == "UPCOMING"

    r = client.post("/api/bookings/BK-C1C/cancel", headers={"X-API-Key": att_key})
    assert r.status_code == 200
    assert db.get_booking_by_id("BK-C1C")["status"] == "CANCELLED"

    r = client.post("/api/bookings/BK-C1A/cancel", headers={"X-API-Key": owner_key})
    assert r.status_code == 200
    assert db.get_booking_by_id("BK-C1A")["status"] == "CANCELLED"


def test_legacy_main_lot_is_not_attendant_visible(client):
    owner_key, _ = _operator("owner")
    att_key, _ = _operator("attendant")

    att_ids = {
        lot["id"]
        for lot in client.get("/api/lots", headers={"X-API-Key": att_key}).json()
    }
    assert "main" not in att_ids

    owner_ids = {
        lot["id"]
        for lot in client.get("/api/lots", headers={"X-API-Key": owner_key}).json()
    }
    assert "main" in owner_ids
