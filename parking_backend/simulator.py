"""Simulator mode: virtual sensors for the default lot.

When PARKX_SIMULATE=1 the server publishes the same snapshots the Blynk
poller produces (parking_backend.blynk._snapshot) from in-memory virtual
state instead of polling real ESP32 hardware, so the whole dashboard
runs with no hardware attached. /api/status and the rest of the API see
identical shapes; status additionally reports simulation=true so the UI
can say plainly that no hardware is connected.

State is per-process memory: it resets on restart, and the boot seed
(bay 1 and 3 occupied, gate open) is reapplied. Supported actions mirror
the old Blynk override set (entry/exit/gate_off/fill/reset) plus direct
ones (clear, gate toggle, occupy/free a single bay).
"""

import parking_backend.config as config
import parking_backend.blynk as blynk
from parking_backend.database import log_event

# Virtual bay state of the default lot. 1 = free, 0 = occupied, matching
# the hardware convention used everywhere else in the app.
_virtual = {"slots": [1, 1, 1], "gate": 0, "distance": 0.0}


def is_enabled() -> bool:
    return bool(getattr(config, "SIMULATE_MODE", False))


def default_lot_id() -> str:
    return blynk._default_lot_id()


def _lot_id() -> str:
    return default_lot_id()


def _ensure_size():
    n = blynk._lot_slot_count(_lot_id())
    slots = _virtual["slots"]
    if len(slots) < n:
        slots.extend([1] * (n - len(slots)))
    elif len(slots) > n:
        del slots[n:]
    return n


def snapshot() -> dict:
    return blynk._snapshot(
        list(_virtual["slots"]),
        int(_virtual["gate"]),
        float(_virtual["distance"]),
        True,
    )


def publish(detail: str = "") -> dict:
    """Write the virtual state into the live snapshots the API reads,
    mirror the default lot into the legacy global, and log the event."""
    _ensure_size()
    snap = snapshot()
    lot_id = _lot_id()
    blynk.lot_states[lot_id] = snap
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


def seed_demo() -> dict:
    """Demo state shown on boot and by POST /api/simulate/seed:
    bay 1 and 3 occupied, bay 2 free, gate open."""
    n = _ensure_size()
    slots = [0, 1, 0][:n] + [1] * max(0, n - 3)
    _virtual.update(slots=slots[:n], gate=1, distance=8.0)
    return publish("sim_seed")


def reset() -> dict:
    n = _ensure_size()
    _virtual.update(slots=[1] * n, gate=0, distance=0.0)
    return publish("sim_reset")


def apply(action: str, slot=None) -> dict:
    """Apply one named action to the virtual state and publish it.
    Raises ValueError on unknown actions or bad slot numbers."""
    action = (action or "").strip().lower()
    n = _ensure_size()

    def _slot_or_raise() -> int:
        if slot is None or not (1 <= int(slot) <= n):
            raise ValueError(f"slot must be between 1 and {n}.")
        return int(slot) - 1

    if action == "fill":
        _virtual["slots"] = [0] * n
        _virtual["distance"] = 150.0
    elif action == "clear":
        _virtual["slots"] = [1] * n
        _virtual["gate"] = 0
        _virtual["distance"] = 0.0
    elif action == "gate":
        _virtual["gate"] = 0 if _virtual["gate"] else 1
        _virtual["distance"] = 8.0 if _virtual["gate"] else 0.0
    elif action in ("gate_open", "open", "entry", "exit"):
        _virtual["gate"] = 1
        _virtual["distance"] = 8.0
    elif action in ("gate_close", "close", "gate_off"):
        _virtual["gate"] = 0
        _virtual["distance"] = 0.0
    elif action == "occupy":
        _virtual["slots"][_slot_or_raise()] = 0
    elif action == "free":
        _virtual["slots"][_slot_or_raise()] = 1
    elif action == "reset":
        return reset()
    else:
        raise ValueError(f"Unknown simulation action {action!r}.")

    detail = f"sim_{action}" + (f" slot={slot}" if slot is not None else "")
    return publish(detail)
