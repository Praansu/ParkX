# ParkX

[![CI](https://img.shields.io/github/actions/workflow/status/Praansu/ParkX/ci.yml?style=flat-square)](https://github.com/Praansu/ParkX/actions)
[![License](https://img.shields.io/badge/License-MIT-1F2328?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10+-1F2328?style=flat-square&logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-1F2328?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![ESP32](https://img.shields.io/badge/ESP32-firmware-1F2328?style=flat-square&logo=espressif&logoColor=white)](https://espressif.com)
[![Docker](https://img.shields.io/badge/Docker-ready-1F2328?style=flat-square&logo=docker&logoColor=white)](https://docker.com)

Smart parking across three layers: **ESP32 sensor firmware**, a **FastAPI backend**, and a **dashboard** served by the same backend. I got tired of circling parking lots, and I wanted to feel what an IoT project with real moving parts is like.

**Live demo (simulator mode, no hardware attached): https://parkx-rho.vercel.app**

## How it works

```mermaid
flowchart LR
    subgraph FH["ESP32 firmware (smart_parking_v2)"]
        S["IR slot sensors V0-V2<br/>ultrasonic entry V4<br/>exit IR, servo gate V5"]
    end
    S -->|"Blynk cloud, virtual pins V0-V8, push every 2s"| B
    subgraph FB["FastAPI backend (parking_backend)"]
        B["Polls Blynk every 2s"]
        B --> DB[("SQLite<br/>events, alerts, bookings,<br/>lots, slots, payments")]
        B --> AN["Anomaly loop<br/>stuck bay, full lot, offline sensor"]
        B --> API["JSON API + serves dashboard"]
    end
    API -->|"dashboard polls /status every 2s"| D["Dashboard (frontend/)<br/>green = free, red = taken"]
    P["Khalti / eSewa / test payments"] -->|"server-side verify only"| B
    C["Chatbot: Ollama, then Groq fallback"] -->|"checks live bay state first"| B
```

![ParkX dashboard running locally with no hardware attached](docs/dashboard.png)

*Dashboard on a fresh local run: all three bays read free because no ESP32 is connected, and the Blynk banner says so instead of faking sensor data.*

No WebSockets — plain polling. The dashboard refreshes bay state, bookings, analytics and alerts on a 2-second tick, which is plenty for parked cars.

## Hardware (ESP32 firmware, `smart_parking_v2/`)

- 3 IR sensors for bay occupancy, one ultrasonic sensor at entry, one IR at exit
- Servo gate (tuned open/close angles in the sketch), traffic LEDs, 20x4 I2C LCD
- Publishes to Blynk: V0–V2 slot states, V3 free count, V4 distance, V5 gate, V6–V8 booking flags
- Non-blocking state machine — sensor reads every 400ms, cloud push every 2s

To flash it: copy `config.h.example` to `config.h`, put in your WiFi credentials and Blynk token, open the `.ino` in Arduino IDE with the ESP32 core installed.

## Backend (`parking_backend/`)

FastAPI app (`main.py`, lifespan-managed). Two background loops start with the server: a Blynk poll loop and an anomaly loop (flags a bay stuck occupied 6+ hours, a lot full 60+ minutes, or a sensor offline 5+ minutes). SQLite tables: `events`, `alerts`, `bookings`, plus `lots`, `slots`, `payments`, `operators`.

| Endpoint | Method | What it does |
|----------|--------|-------------|
| `/status` | GET | Live bay state, free count, gate (`?lot_id=` for other lots) |
| `/simulate` | POST | Fake a sensor reading — demo without hardware (see simulator mode below) |
| `/simulate/seed` | POST | Reload the seeded demo state (simulator mode only) |
| `/bookings` | GET / POST | List (optional `?lot_id=`) / create bookings with per-lot pricing |
| `/lots` | GET / POST | List lots (attendant) / create a lot with slot count + pricing (owner) |
| `/bookings/{id}/cancel` | POST | Cancel a booking |
| `/chat` | POST | Parking chatbot (see below) |
| `/analytics` | GET | Occupancy aggregates for the dashboard charts |
| `/predict` | GET | Demand outlook served to the dashboard |
| `/alerts` | GET | Anomaly alerts, latest first (operator key) |
| `/anpr` | GET / POST | Number-plate endpoint — disabled stub unless an ESP32-CAM is attached |

Operator endpoints (`/bookings` list, cancel, `/simulate`, `/alerts`) need an `X-API-Key` header (the simulate endpoints are open only while simulator mode is on; see below). Roles: owner (everything) vs attendant (bookings + alerts). Set `ADMIN_API_KEY` once, restart, then remove it — the key hash lives in the DB.

Lot ownership (Cloud C1, first slice): a lot created through the API is stamped with the creating operator. Owner keys see every lot; attendant keys list only lots stamped with their own operator id, see only those lots' bookings, and can cancel only bookings in them. Legacy and simulator demo lots have no owner: they stay visible to owner keys, and simulator mode remains the open sandbox it was. Public status and booking creation are unchanged — ownership scopes operator work, not driver-facing reads.

The chatbot (`ai.py`) tries local Ollama first (`llama3.2:3b`), falls back to Groq (`llama-3.1-8b-instant`). It parses fuzzy dates ("tomorrow", "next Monday") into real dates, checks live bay state and existing bookings before answering, and quotes prices. It works well for booking questions; anything outside parking, it will happily make up — that's on the TODO list to constrain.

## Payments (Khalti / eSewa / test mode)

Bookings carry a `payment_status` driven by a strict state machine (`UNPAID → PENDING → PAID | FAILED`, `PAID → REFUNDED`). A booking is never marked PAID from a client callback — only server-side verification flips it.

| Endpoint | Method | What it does |
|----------|--------|-------------|
| `/payments/initiate` | POST | Start a payment for a booking → returns gateway pay URL |
| `/payments/status/{txn}` | GET | Server-side verification poll (the only path to PAID) |
| `/payments/esewa/callback` | POST | eSewa signed redirect handler (HMAC-verified) |
| `/payments/test/settle/{txn}` | POST | Test-mode only, owner key: flip a simulated payment to PAID |

Without gateway keys everything runs on the built-in simulator: create a booking, initiate payment, settle it, watch the status flip — no real money, no secrets. Khalti (REST: initiate → `pidx` → lookup) and eSewa (HMAC-signed form + signed callback) plug in via the same gateway interface once you hold merchant credentials (registered company + PAN). See `parking_backend/payments.py` and `STARTUP.md` for the full picture. Tests live in `tests/` (`pytest -q`).

## Quick Start

```bash
# 1. Backend
cp .env.example .env        # fill in BLYNK_TOKEN at minimum
pip install -r requirements.txt
python backend.py           # dashboard at http://localhost:8000

# 2. No hardware? Run in simulator mode instead (see below):
PARKX_SIMULATE=1 python backend.py   # dashboard at http://localhost:8000
curl -X POST http://localhost:8000/api/simulate -H "Content-Type: application/json" -d '{"action": "fill"}'
```

## Running without hardware (simulator mode)

With `PARKX_SIMULATE=1` the backend skips Blynk polling entirely and a virtual sensor state (`parking_backend/simulator.py`) publishes the same snapshots real hardware would, so `/api/status`, bookings, analytics and the dashboard all work with nothing plugged in. Status additionally reports `"simulation": true` and `"source": "simulation"`, and the dashboard shows an amber "Simulator - Demo Mode" chip plus a banner saying no ESP32 is connected, instead of pretending otherwise.

On boot the simulator seeds a demo state (bay 1 and 3 occupied, bay 2 free, gate open). Drive it with:

| Action (`POST /api/simulate`) | Effect |
|---|---|
| `fill` / `clear` | Occupy every bay / free every bay |
| `occupy`, `free` | One bay, with `"slot": 1..N` |
| `gate` | Toggle the barrier |
| `entry`, `exit`, `gate_off` | Legacy actions the dashboard's Simulate buttons use |
| `reset` | All bays free, gate closed |

`POST /api/simulate/seed` reloads the seeded demo state at any time. Every action is logged to the events table as `simulated`, so the analytics charts move too. Virtual state is in-memory and resets on restart (the seed is reapplied on boot).

Three demo lots are seeded on boot — the default lot (bay 2 free), a full downtown lot, and a nearly full riverside lot — each with independent virtual state. The lot picker in the dashboard status strip switches between them, and the Simulate buttons drive whichever lot is selected. `POST /api/simulate` and `POST /api/simulate/seed` accept a `lot_id`; `GET /api/public-lots` lists lots for the picker without an operator key.

![Downtown demo lot selected in the lot picker](docs/simulator-lots.png)

*Downtown selected: full and gate closed, while the default lot keeps its own state. Switching lots keeps each lot's virtual bays where you left them.*

![ParkX dashboard in simulator mode](docs/simulated-dashboard.png)

*Dashboard in simulator mode: seeded demo state with the simulator banner visible. The hosted demo at https://parkx-rho.vercel.app runs exactly this mode (`api/index.py` forces it and puts SQLite in `/tmp`, so demo data resets when the function recycles and the seed is reapplied).*

One caution: the simulate endpoints are unauthenticated in simulator mode, because there is no real lot behind them. Never enable simulator mode on a server watching actual hardware; with it off, `/api/simulate` keeps its owner-key guard and acts as a Blynk override.

Optional extras in `.env`: `OLLAMA_*` / `GROQ_*` for the chatbot, Gmail app-password settings for email alerts, `DB_PATH`, `PORT`.

## Limitations

- ANPR is a stub (`ANPR_ENABLED = False`, OCR deps commented out of requirements). Real plate recognition needs an ESP32-CAM plus `easyocr`/`pillow` on the server.
- Email alerts need a Gmail app password; without one they're silently skipped.
- The chatbot has no guardrails outside the parking domain.
- Multi-lot backend is done (`lots` + `slots` tables, per-lot pricing, `/lots` CRUD) but the dashboard and ESP32 kits still speak the 3-bay default lot — analytics reports `tracked_bays` coverage honestly for bigger lots. Frontend multi-lot picker + N-bay firmware variants are the next build.

## Project Layout

```
backend.py              — launcher (loads .env, starts uvicorn)
parking_backend/
  main.py               — FastAPI app, lifespan loops, serves frontend/
  routes.py             — all API endpoints
  blynk.py              — Blynk polling + anomaly detection
  simulator.py          — virtual sensors for hardware-free demo mode (PARKX_SIMULATE=1)
  ai.py                 — chatbot (Ollama → Groq fallback)
  payments.py           — gateway interface (Khalti / eSewa / test) + state machine
  auth.py               — operator API keys (owner / attendant roles)
  database.py           — SQLite: events, alerts, bookings, payments, operators, lots, slots
  config.py             — env-driven settings
tests/                  — pytest: payments state machine, gateways, auth, multi-lot, simulator
api/index.py            — Vercel entrypoint for the hosted simulator demo
frontend/               — dashboard (index.html, app.js, style.css)
smart_parking_v2/       — ESP32 firmware (.ino + config.h.example)
```

## What I Learned

ESP32 firmware is finicky — one wrong pin is an hour of debugging. Polling beats WebSockets when the data changes this slowly; I started wanting sockets and dropped them once I did the math (2-second car-park state doesn't need a persistent connection). IoT + web is far more moving parts than a pure software project, and far more satisfying when the gate actually opens.

## License

MIT — use it, break it, improve it.