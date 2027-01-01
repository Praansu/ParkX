import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

import parking_backend.config as config
import parking_backend.database as db
import parking_backend.blynk as blynk
import parking_backend.simulator as simulator
from parking_backend.auth import seed_admin_from_env
from parking_backend.routes import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    seed_admin_from_env()

    poll_task = anomaly_task = None
    if simulator.is_enabled():
        # Virtual sensors replace the Blynk poller: seed the demo state
        # and let /api/simulate drive it. No hardware is contacted.
        seeded = simulator.seed_all_demo_lots()
        print("[ParkX] Simulator mode ON: virtual sensors, Blynk polling disabled.")
        print(f"[ParkX] Seeded demo lots: {', '.join(sorted(seeded))}")
    else:
        poll_task = asyncio.create_task(blynk.poll_loop())
        anomaly_task = asyncio.create_task(blynk.anomaly_loop())
        print(
            f"[ParkX] Polling Blynk every {config.POLL_INTERVAL}s | Anomaly check every {config.ANOMALY_CHECK_INTERVAL}s"
        )

    print(f"[ParkX] Running on http://localhost:{config.PORT}")

    yield

    for task in (poll_task, anomaly_task):
        if task:
            task.cancel()
    print("[ParkX] Shut down.")


app = FastAPI(title="ParkX", version="3.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)

# Serve frontend as static files so http://localhost:8000 shows the dashboard.
# Resolved from this file, not the process cwd, so hosted entrypoints
# (e.g. Vercel's api/index.py) find it regardless of working directory.
_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
