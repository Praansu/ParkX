"""Vercel entrypoint for the public ParkX demo deployment.

This file exists only for the hosted demo: simulator mode is forced on
(no ESP32 or Blynk token on the demo server) and SQLite lives in /tmp,
so demo data resets whenever the function instance recycles. Running
the real backend locally does not use this file; see README.md.
"""

import os

os.environ["PARKX_SIMULATE"] = "1"
os.environ.setdefault("DB_PATH", "/tmp/parkx.db")

from parking_backend.main import app  # noqa: E402,F401
