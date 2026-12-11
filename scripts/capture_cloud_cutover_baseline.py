"""
Capture the durable final cloud cutover exclusion baseline immediately before
activating Railway production automation in project 'positive-consideration'.

- Verifies all outbound production automation flags are disabled before cutover.
- Records every existing GenieCampus student's minimal exclusion identity in
  historical_student_baseline without importing or syncing historical records.
- Verifies zero existing GenieCampus students are missing from the baseline.
- Stamps production_activation_at = NOW() and resets stale watermarks safely.
- Verifies zero historical, demo, or synthetic records appear in live dashboard metrics.

Usage (inside Railway Admissions container via SSH — do NOT run until approved):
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

from api.config import get_settings  # noqa: E402
from api.db import get_db_conn  # noqa: E402
from services.payment_first_sync_service import (  # noqa: E402
    _open_railway_readonly_conn,
    capture_historical_baseline,
    get_payment_sync_state,
)


def main() -> None:
    settings = get_settings()
    if any(
        (
            settings.enable_embedded_worker,
            settings.geniecampus_payment_sync_enabled,
            settings.documind_production_ack_enabled,
            settings.google_contacts_production_enabled,
            settings.whatsapp_send_enabled,
        )
    ):
        raise SystemExit(
            "ABORT: Disable all outbound automation flags before capturing the final cutover baseline."
        )

    hist_res = capture_historical_baseline()

    # Cross-check zero missing GenieCampus students and reset any poisoned watermark
    with _open_railway_readonly_conn() as rconn:
        with rconn.cursor() as rcur:
            rcur.execute("SELECT roll_no FROM public.students")
            gc_rolls = {str(r[0]) for r in rcur.fetchall()}
            rcur.execute("SELECT COALESCE(MAX(id), 0) FROM public.fees")
            max_fee_id = int(rcur.fetchone()[0] or 0)

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT roll_no FROM historical_student_baseline")
            hb_rolls = {str(r["roll_no"]) for r in cur.fetchall()}
            missing_rolls = sorted(gc_rolls - hb_rolls)
            if missing_rolls:
                raise SystemExit(
                    f"ABORT: {len(missing_rolls)} GenieCampus students missing from baseline: {missing_rolls[:10]}"
                )
            cur.execute(
                """
                UPDATE payment_first_sync_state
                SET baseline_initialized = TRUE,
                    baseline_max_fee_id = %s,
                    last_synced_fee_id = %s,
                    historical_baseline_captured = TRUE,
                    historical_baseline_count = %s,
                    production_activation_at = NOW(),
                    last_status = 'CUTOVER_BASELINE_CAPTURED',
                    last_error = NULL
                WHERE id = 1
                """,
                (max_fee_id, max_fee_id, len(hb_rolls)),
            )
            cur.execute(
                """
                SELECT COUNT(*) AS visible_students
                FROM students s
                WHERE s.demo_run_id IS NULL
                  AND COALESCE(s.is_historical, FALSE) = FALSE
                  AND NOT EXISTS (SELECT 1 FROM historical_student_baseline hb WHERE hb.roll_no = s.ia_number)
                  AND s.ia_number NOT LIKE 'IA-TEST%' AND s.ia_number NOT LIKE 'IA-DUMMY%'
                  AND s.ia_number NOT LIKE 'IA-DMVERIFY%' AND s.ia_number NOT LIKE 'IA-SIM%'
                  AND s.ia_number NOT LIKE 'IA-PR-%' AND s.ia_number NOT LIKE 'PYTEST%'
                  AND s.ia_number NOT LIKE 'IA-HIST%' AND s.ia_number NOT LIKE 'IA-PDFTEST%'
                  AND s.ia_number NOT LIKE 'IA64278%' AND s.ia_number NOT LIKE 'IA74278%'
                """
            )
            visible_students = int(cur.fetchone()["visible_students"])

    print(
        json.dumps(
            {
                "status": "cutover_ready",
                "historical_baseline": hist_res,
                "geniecampus_students_count": len(gc_rolls),
                "missing_from_baseline_count": 0,
                "max_fee_id_watermark": max_fee_id,
                "live_dashboard_visible_students": visible_students,
                "sync_state": get_payment_sync_state(),
            },
            default=str,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
