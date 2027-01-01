"""Simulator mode: virtual sensors, one independent state per lot.

When PARKX_SIMULATE=1 the server publishes the same snapshots the Blynk
poller produces (parking_backend.blynk._snapshot) from in-memory virtual
state instead of polling real ESP32 hardware, so the whole dashboard
runs with no hardware attached. /api/status and the rest of the API see
identical shapes; status additionally reports simulation=true so the UI
can say plainly that no hardware is connected.

Each lot carries its own virtual bays. The default lot keeps the
original demo seed (bay 1 and 3 occupied, gate open); the two extra
demo lots seeded on boot (downtown full, riverside nearly full) exist
so the dashboard lot picker has somewhere real to switch between.
Actions without a lot_id target the default lot, as they always have.

State is per-process memory: it resets on restart and the boot seeds
are reapplied. Supported actions mirror the old Blynk override set
(entry/exit/gate_off/fill/reset) plus direct ones (clear, gate toggle,
occupy/free a single bay).
"""

import parking_backend.config as config
import parking_backend.blynk as blynk
import parking_backend.database as db
from parking_backend.database import log_event

# Extra 3-bay lots created on boot in simulator mode so the hosted demo
# shows more than one lot. Patterns differ on purpose: switching lots
# should visibly switch state, not show the same picture three times.
DEMO_LOTS = {
    "downtown": {
        "name": "Downtown Demo Lot",
        "slots": [0, 0, 0],
        "gate": 0,
        "distance": 150.0,
    },
    "riverside": {
        "name": "Riverside Demo Lot",
        "slots": [0, 0, 1],
        "gate": 1,
        "distance": 8.0,
    },
}

# Virtual bay state per lot_id. 1 = free, 0 = occupied, matching the
# hardware convention used everywhere else in the app.
_virtuals: dict = {}


def is_enabled() -> bool:
    return bool(getattr(config, "SIMULATE_MODE", False))


def default_lot_id() -> str:
    return blynk._default_lot_id()


def _resolve(lot_id=None) -> str:
    return lot_id or default_lot_id()


def _state_for(lot_id: str) -> dict:
    state = _virtuals.get(lot_id)
    if state is None:
        state = {"slots": [1, 1, 1], "gate": 0, "distance": 0.0}
        _virtuals[lot_id] = state
    return state


def _ensure_size(state: dict, lot_id: str):
    n = blynk._lot_slot_count(lot_id)
    slots = state["slots"]
    if len(slots) < n:
        slots.extend([1] * (n - len(slots)))
    elif len(slots) > n:
        del slots[n:]
    return n


def snapshot(lot_id=None) -> dict:
    lot_id = _resolve(lot_id)
    state = _state_for(lot_id)
    return blynk._snapshot(
        list(state["slots"]),
        int(state["gate"]),
        float(state["distance"]),
        True,
    )


def publish(detail: str = "", lot_id=None) -> dict:
    """Write one lot's virtual state into the live snapshots the API
    reads, mirror the default lot into the legacy global, log the event."""
    lot_id = _resolve(lot_id)
    state = _state_for(lot_id)
    _ensure_size(state, lot_id)
    snap = snapshot(lot_id)
    blynk.lot_states[lot_id] = snap
    if lot_id == default_lot_id():
        blynk._publish_default_snapshot(lot_id)
    cols = (snap["slots"][:3] + [1, 1, 1])[:3]
    log_event(
        cols[0],
        cols[1],
        cols[2],
        snap["gate"],
        "simulated",
        detail,
        lot_id=lot_id,
    )
    return snap


def _seed_pattern(lot_id: str, slots: list, gate: int, distance: float) -> dict:
    state = _state_for(lot_id)
    n = _ensure_size(state, lot_id)
    padded = (list(slots) + [1] * n)[:n]
    state.update(slots=padded, gate=gate, distance=distance)
    return publish("sim_seed", lot_id=lot_id)


def seed_demo(lot_id=None) -> dict:
    """Seed one lot's demo state. The default lot gets the original
    pattern (bay 1 and 3 occupied, gate open); named demo lots get
    their own patterns from DEMO_LOTS; any other lot gets the default
    pattern fitted to its bay count."""
    lot_id = _resolve(lot_id)
    if lot_id in DEMO_LOTS:
        spec = DEMO_LOTS[lot_id]
        return _seed_pattern(lot_id, spec["slots"], spec["gate"], spec["distance"])
    state = _state_for(lot_id)
    n = _ensure_size(state, lot_id)
    slots = [0, 1, 0][:n] + [1] * max(0, n - 3)
    state.update(slots=slots[:n], gate=1, distance=8.0)
    return publish("sim_seed", lot_id=lot_id)


def seed_all_demo_lots() -> dict:
    """Boot seeding: default lot plus the two demo lots (created in the
    DB if missing). Returns {lot_id: snapshot}."""
    for lot_id, spec in DEMO_LOTS.items():
        if db.get_lot(lot_id) is None:
            try:
                db.create_lot(lot_id, spec["name"], 3)
            except Exception as e:
                print(f"[SIM] could not create demo lot {lot_id}: {e}")
    seeded = {default_lot_id(): seed_demo()}
    for lot_id in DEMO_LOTS:
        if db.get_lot(lot_id) is not None:
            seeded[lot_id] = seed_demo(lot_id)
    return seeded


def reset(lot_id=None) -> dict:
    lot_id = _resolve(lot_id)
    state = _state_for(lot_id)
    n = _ensure_size(state, lot_id)
    state.update(slots=[1] * n, gate=0, distance=0.0)
    return publish("sim_reset", lot_id=lot_id)


def apply(action: str, slot=None, lot_id=None) -> dict:
    """Apply one named action to one lot's virtual state and publish it.
    Raises ValueError on unknown actions or bad slot numbers."""
    lot_id = _resolve(lot_id)
    state = _state_for(lot_id)
    action = (action or "").strip().lower()
    n = _ensure_size(state, lot_id)

    def _slot_or_raise() -> int:
        if slot is None or not (1 <= int(slot) <= n):
            raise ValueError(f"slot must be between 1 and {n}.")
        return int(slot) - 1

    if action == "fill":
        state["slots"] = [0] * n
        state["distance"] = 150.0
    elif action == "clear":
        state["slots"] = [1] * n
        state["gate"] = 0
        state["distance"] = 0.0
    elif action == "gate":
        state["gate"] = 0 if state["gate"] else 1
        state["distance"] = 8.0 if state["gate"] else 0.0
    elif action in ("gate_open", "open", "entry", "exit"):
        state["gate"] = 1
        state["distance"] = 8.0
    elif action in ("gate_close", "close", "gate_off"):
        state["gate"] = 0
        state["distance"] = 0.0
    elif action == "occupy":
        state["slots"][_slot_or_raise()] = 0
    elif action == "free":
        state["slots"][_slot_or_raise()] = 1
    elif action == "reset":
        return reset(lot_id)
    else:
        raise ValueError(f"Unknown simulation action {action!r}.")

    detail = f"sim_{action}" + (f" slot={slot}" if slot is not None else "")
    return publish(detail, lot_id=lot_id)
