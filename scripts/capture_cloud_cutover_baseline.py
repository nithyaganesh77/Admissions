"""
Capture the durable final cloud cutover baseline immediately before activating
Railway production automation in project 'positive-consideration'.

Reads every existing student & fee row from the read-only GenieCampus database,
records them in historical_student_baseline + payment_first_fee_seen, sets
production_activation_at = NOW(), and refreshes paid historical balances in the
dashboard without triggering DocuMind, Google Contacts, or WhatsApp.

Usage (inside Railway container or with DATABASE_URL pointed at Railway tunnel):
  python scripts/capture_cloud_cutover_baseline.py
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BACKEND_DIR = os.path.join(ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from api.db import get_db_conn  # noqa: E402
from services.payment_first_sync_service import (  # noqa: E402
    capture_historical_baseline,
    initialize_payment_baseline,
    sync_historical_paid_students_to_dashboard,
)


def main() -> None:
    hist_res = capture_historical_baseline()
    init_res = initialize_payment_baseline()
    dash_res = sync_historical_paid_students_to_dashboard()
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE payment_first_sync_state SET production_activation_at = NOW() WHERE id = 1"
            )
    print(
        json.dumps(
            {
                "historical_baseline": hist_res,
                "payment_baseline": init_res,
                "dashboard_sync": dash_res,
            },
            default=str,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
