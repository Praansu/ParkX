"""Simulator mode: virtual sensors publishing the same /api/status shape
as real hardware, seed/action endpoints, and the owner guard that still
applies when simulator mode is off."""

import secrets

import pytest
from fastapi.testclient import TestClient

import parking_backend.config as config
import parking_backend.database as db
from parking_backend.auth import create_operator
from parking_backend.main import app


@pytest.fixture(scope="module", autouse=True)
def _db():
    db.init_db()
    yield


@pytest.fixture()
def sim_client(monkeypatch):
    monkeypatch.setattr(config, "SIMULATE_MODE", True)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def hw_client(monkeypatch):
    monkeypatch.setattr(config, "SIMULATE_MODE", False)
    with TestClient(app) as c:
        yield c


def _status(c):
    r = c.get("/api/status")
    assert r.status_code == 200
    return r.json()


def test_status_shape_unchanged_when_mode_off(hw_client):
    d = _status(hw_client)
    assert d["simulation"] is False
    assert d["source"] == "hardware"
    for key in ("slot1", "slot2", "slot3", "gate", "online", "free", "slots"):
        assert key in d
    assert len(d["slots"]) == 3


def test_seed_loads_demo_state(sim_client):
    r = sim_client.post("/api/simulate/seed")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "simulation"
    assert body["slots"] == [0, 1, 0]
    assert body["gate"] == 1

    d = _status(sim_client)
    assert d["simulation"] is True
    assert d["source"] == "simulation"
    assert d["slots"] == [0, 1, 0]
    assert d["slot2"] == 1
    assert d["free"] == 1
    assert d["online"] is True


def test_fill_and_clear(sim_client):
    r = sim_client.post("/api/simulate", json={"action": "fill"})
    assert r.status_code == 200
    assert _status(sim_client)["slots"] == [0, 0, 0]
    assert _status(sim_client)["free"] == 0

    r = sim_client.post("/api/simulate", json={"action": "clear"})
    assert r.status_code == 200
    d = _status(sim_client)
    assert d["slots"] == [1, 1, 1]
    assert d["gate"] == 0


def test_occupy_and_free_single_bay(sim_client):
    sim_client.post("/api/simulate", json={"action": "clear"})
    r = sim_client.post("/api/simulate", json={"action": "occupy", "slot": 2})
    assert r.status_code == 200
    assert _status(sim_client)["slots"] == [1, 0, 1]

    r = sim_client.post("/api/simulate", json={"action": "free", "slot": 2})
    assert r.status_code == 200
    assert _status(sim_client)["slots"] == [1, 1, 1]


def test_occupy_validates_slot(sim_client):
    for body in (
        {"action": "occupy"},
        {"action": "occupy", "slot": 9},
        {"action": "free", "slot": 0},
    ):
        r = sim_client.post("/api/simulate", json=body)
        assert r.status_code == 400, body


def test_gate_toggle_and_legacy_actions(sim_client):
    sim_client.post("/api/simulate", json={"action": "clear"})
    r = sim_client.post("/api/simulate", json={"action": "gate"})
    assert r.json()["gate"] == 1
    r = sim_client.post("/api/simulate", json={"action": "gate"})
    assert r.json()["gate"] == 0
    # legacy dashboard actions keep working in simulator mode
    sim_client.post("/api/simulate", json={"action": "entry"})
    assert _status(sim_client)["gate"] == 1
    sim_client.post("/api/simulate", json={"action": "gate_off"})
    assert _status(sim_client)["gate"] == 0


def test_unknown_action_rejected(sim_client):
    r = sim_client.post("/api/simulate", json={"action": "explode"})
    assert r.status_code == 400


def test_sim_actions_are_logged_as_events(sim_client):
    sim_client.post("/api/simulate", json={"action": "fill"})
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT event_type, detail FROM events WHERE event_type = 'simulated'"
        ).fetchall()
    assert any("sim_fill" in r["detail"] for r in rows)


def test_simulate_still_owner_guarded_when_mode_off(hw_client):
    suffix = secrets.token_hex(3)
    owner_key = create_operator(f"sim-owner-{suffix}", role="owner")
    att_key = create_operator(f"sim-att-{suffix}", role="attendant")

    r = hw_client.post("/api/simulate", json={"action": "fill"})
    assert r.status_code == 401

    r = hw_client.post(
        "/api/simulate",
        json={"action": "fill"},
        headers={"X-API-Key": att_key},
    )
    assert r.status_code == 403

    r = hw_client.post(
        "/api/simulate",
        json={"action": "fill"},
        headers={"X-API-Key": owner_key},
    )
    assert r.status_code == 200
    assert r.json()["mode"] == "override"

    # seed stays unavailable without simulator mode, even for owners
    r = hw_client.post("/api/simulate/seed", headers={"X-API-Key": owner_key})
    assert r.status_code == 400


def _status_for(c, lot_id):
    r = c.get(f"/api/status?lot_id={lot_id}")
    assert r.status_code == 200
    return r.json()


def test_demo_lots_seeded_with_different_states(sim_client):
    main = _status_for(sim_client, "main")
    downtown = _status_for(sim_client, "downtown")
    riverside = _status_for(sim_client, "riverside")
    assert main["slots"] == [0, 1, 0]
    assert main["gate"] == 1
    assert downtown["slots"] == [0, 0, 0]
    assert downtown["gate"] == 0
    assert downtown["free"] == 0
    assert riverside["slots"] == [0, 0, 1]
    assert riverside["gate"] == 1


def test_lot_state_is_independent(sim_client):
    r = sim_client.post("/api/simulate", json={"action": "clear", "lot_id": "downtown"})
    assert r.status_code == 200
    assert r.json()["lot_id"] == "downtown"
    assert _status_for(sim_client, "downtown")["slots"] == [1, 1, 1]
    # the default lot keeps its own seeded state throughout
    assert _status_for(sim_client, "main")["slots"] == [0, 1, 0]

    r = sim_client.post(
        "/api/simulate", json={"action": "occupy", "slot": 3, "lot_id": "riverside"}
    )
    assert r.status_code == 200
    assert _status_for(sim_client, "riverside")["slots"] == [0, 0, 0]
    assert _status_for(sim_client, "downtown")["slots"] == [1, 1, 1]


def test_seed_one_lot_at_a_time(sim_client):
    sim_client.post("/api/simulate", json={"action": "clear", "lot_id": "downtown"})
    r = sim_client.post("/api/simulate/seed?lot_id=downtown")
    assert r.status_code == 200
    assert r.json()["lot_id"] == "downtown"
    assert r.json()["slots"] == [0, 0, 0]
    assert _status_for(sim_client, "downtown")["gate"] == 0


def test_simulate_unknown_lot_is_404(sim_client):
    r = sim_client.post("/api/simulate", json={"action": "fill", "lot_id": "nope"})
    assert r.status_code == 404
    r = sim_client.post("/api/simulate/seed?lot_id=nope")
    assert r.status_code == 404


def test_public_lots_listed_without_a_key(sim_client):
    r = sim_client.get("/api/public-lots")
    assert r.status_code == 200
    lots = r.json()
    assert {lot["id"] for lot in lots} >= {"main", "downtown", "riverside"}
    for lot in lots:
        assert set(lot) == {"id", "name", "slot_count"}
