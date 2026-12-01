import json
from datetime import datetime, timedelta, timezone
from typing import Any

from api.db import get_db_conn
from api.security import mask_phone, normalize_indian_phone, sanitize_text


def process_enquiry(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Create or update an enquiry with sibling-safe deduplication.
    Matches on (parent_phone, LOWER(student_name)) so siblings sharing
    a parent phone number are kept as separate records.
    """
    student_name = sanitize_text(payload["student_name"])
    parent_name = sanitize_text(payload["parent_name"])
    parent_phone = normalize_indian_phone(payload["parent_phone"])
    student_phone = (
        normalize_indian_phone(payload["student_phone"])
        if payload.get("student_phone")
        else None
    )
    class_grade = sanitize_text(str(payload["class_grade"]))
    board = sanitize_text(payload["board"])
    subjects = [sanitize_text(s) for s in payload.get("subjects", []) if s]
    source = payload.get("enquiry_source", "walk_in")
    consent = bool(payload.get("whatsapp_consent", False))
    counselor = sanitize_text(payload.get("assigned_counselor") or "Admissions Desk")
    note_text = sanitize_text(payload.get("notes") or f"Enquiry received via {source}")

    now_iso = datetime.now(timezone.utc).isoformat()
    new_interaction = {
        "timestamp": now_iso,
        "source": source,
        "note": note_text,
    }

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, student_name, parent_name, parent_phone, followup_status,
                       assigned_counselor, whatsapp_consent, interaction_history
                FROM enquiries
                WHERE parent_phone = %s AND LOWER(student_name) = LOWER(%s)
                  AND followup_status NOT IN ('Closed', 'Lost')
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (parent_phone, student_name),
            )
            existing = cur.fetchone()

            if existing:
                history = existing["interaction_history"] or []
                history.append(new_interaction)
                cur.execute(
                    """
                    UPDATE enquiries
                    SET interaction_history = %s::jsonb,
                        whatsapp_consent = whatsapp_consent OR %s,
                        updated_at = NOW()
                    WHERE id = %s
                    RETURNING id, student_name, parent_name, parent_phone, student_phone,
                              class_grade, board, subjects, enquiry_source, followup_status,
                              assigned_counselor, whatsapp_consent, next_followup_at
                    """,
                    (json.dumps(history), consent, existing["id"]),
                )
                updated = cur.fetchone()
                return {
                    "action": "updated",
                    "duplicate": True,
                    "enquiry": {**updated, "id": str(updated["id"])},
                    "masked_parent_phone": mask_phone(parent_phone),
                }

            next_followup = datetime.now(timezone.utc) + timedelta(hours=24)
            cur.execute(
                """
                INSERT INTO enquiries (
                    external_lead_id, student_name, parent_name, parent_phone, student_phone,
                    class_grade, board, subjects, enquiry_source, followup_status,
                    next_followup_at, assigned_counselor, whatsapp_consent, interaction_history, demo_run_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'New', %s, %s, %s, %s::jsonb, %s)
                RETURNING id, student_name, parent_name, parent_phone, student_phone,
                          class_grade, board, subjects, enquiry_source, followup_status,
                          assigned_counselor, whatsapp_consent, next_followup_at
                """,
                (
                    payload.get("external_lead_id"),
                    student_name,
                    parent_name,
                    parent_phone,
                    student_phone,
                    class_grade,
                    board,
                    subjects,
                    source,
                    next_followup,
                    counselor,
                    consent,
                    json.dumps([new_interaction]),
                    payload.get("demo_run_id"),
                ),
            )
            created = cur.fetchone()
            return {
                "action": "created",
                "duplicate": False,
                "enquiry": {**created, "id": str(created["id"])},
                "masked_parent_phone": mask_phone(parent_phone),
            }


def list_pending_followups() -> list[dict[str, Any]]:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, student_name, parent_name, parent_phone, class_grade, board,
                       enquiry_source, followup_status, next_followup_at, assigned_counselor,
                       whatsapp_consent,
                       (next_followup_at < NOW()) AS is_overdue
                FROM enquiries
                WHERE demo_run_id IS NULL
                  AND followup_status IN ('New', 'Follow-up', 'Interested', 'Pending payment')
                  AND (next_followup_at IS NULL OR next_followup_at <= NOW())
                  AND (last_followup_reminder_at IS NULL OR last_followup_reminder_at::date < CURRENT_DATE)
                ORDER BY next_followup_at ASC NULLS FIRST
                LIMIT 100
                """
            )
            rows = cur.fetchall()
            return [{**r, "id": str(r["id"])} for r in rows]


def update_enquiry_status(
    enquiry_id: str,
    followup_status: str,
    next_followup_at: str | None = None,
    assigned_counselor: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    allowed = {
        "New", "Follow-up", "Interested", "Not interested",
        "Pending payment", "Converted", "Closed",
    }
    if followup_status not in allowed:
        raise ValueError(f"Invalid status '{followup_status}'. Allowed: {sorted(allowed)}")

    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, interaction_history FROM enquiries WHERE id = %s", (enquiry_id,))
            existing = cur.fetchone()
            if not existing:
                raise LookupError(f"Enquiry {enquiry_id} not found")

            history = existing["interaction_history"] or []
            history.append({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "source": "staff_update",
                "note": sanitize_text(notes or f"Status updated to {followup_status}"),
            })
            cur.execute(
                """
                UPDATE enquiries
                SET followup_status = %s,
                    next_followup_at = COALESCE(%s::timestamptz, next_followup_at),
                    assigned_counselor = COALESCE(%s, assigned_counselor),
                    interaction_history = %s::jsonb,
                    updated_at = NOW()
                WHERE id = %s
                RETURNING id, student_name, parent_name, parent_phone, class_grade, board,
                          followup_status, next_followup_at, assigned_counselor, whatsapp_consent
                """,
                (
                    followup_status,
                    next_followup_at,
                    sanitize_text(assigned_counselor) if assigned_counselor else None,
                    json.dumps(history),
                    enquiry_id,
                ),
            )
            row = cur.fetchone()
            return {
                "enquiry": {**row, "id": str(row["id"])},
                "admission_created": False,
                "note": "Converted status requires verified first payment to create admission."
                if followup_status == "Converted"
                else "Status updated.",
            }


def mark_followup_reminded(enquiry_id: str) -> None:
    with get_db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE enquiries SET last_followup_reminder_at = NOW(), updated_at = NOW() WHERE id = %s",
                (enquiry_id,),
            )
