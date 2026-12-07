"""
Shared WhatsApp Batch Group Directory matching helpers.
Supports separate active groups per (board, class_grade, subject, batch)
including Physics, Mathematics, Both, All, and distinct academic years.
"""
from __future__ import annotations

import re
from typing import Any

from integrations.google_contacts import _derive_subject_code, _short_year


def subject_candidates(subjects: str | list[str] | tuple[str, ...] | None) -> tuple[str, list[str]]:
    """Return (canonical_code, lowercase_match_candidates) for a student's subjects."""
    if isinstance(subjects, str):
        raw = subjects.strip().lower()
        if raw in ("p", "physics"):
            return "P", ["physics", "p"]
        if raw in ("m", "math", "maths", "mathematics"):
            return "M", ["mathematics", "maths", "math", "m"]
        if raw in ("b", "both"):
            return "B", ["both", "b"]
        if raw == "all":
            return "All", ["all"]

    code = _derive_subject_code(subjects)
    if code == "P":
        return "P", ["physics", "p"]
    if code == "M":
        return "M", ["mathematics", "maths", "math", "m"]
    if code == "B":
        return "B", ["both", "b"]
    return "All", ["all"]


def resolve_batch_label(
    batch: str | None = None,
    academic_year_from: str | None = None,
    academic_year_to: str | None = None,
    academic_year: str | None = None,
) -> str:
    """Normalize batch / academic year into short form like '26-27' when possible."""
    raw_batch = str(batch or "").strip()
    if raw_batch:
        m = re.match(r"^(?:20)?(\d{2})\s*[-/]\s*(?:20)?(\d{2})$", raw_batch)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
        return raw_batch

    y1 = _short_year(academic_year_from)
    y2 = _short_year(academic_year_to)
    if y1 and y2:
        return f"{y1}-{y2}"

    raw_ay = str(academic_year or "").strip()
    if raw_ay:
        m = re.match(r"^(?:20)?(\d{2})\s*[-/]\s*(?:20)?(\d{2})$", raw_ay)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
        return raw_ay
    return ""


def find_matching_group(
    cur: Any,
    *,
    board: str,
    class_grade: str,
    subjects: str | list[str] | tuple[str, ...] | None = None,
    batch: str | None = None,
    academic_year_from: str | None = None,
    academic_year_to: str | None = None,
    academic_year: str | None = None,
) -> dict[str, Any] | None:
    """Find the best active group_directory row for (board, class_grade, subject, batch)."""
    _, candidates = subject_candidates(subjects)
    resolved_batch = resolve_batch_label(
        batch=batch,
        academic_year_from=academic_year_from,
        academic_year_to=academic_year_to,
        academic_year=academic_year,
    )
    cur.execute(
        """
        SELECT id, board, class_grade, subject, batch, group_name, whatsapp_group_jid, group_invite_link, is_active
        FROM group_directory
        WHERE LOWER(board) = LOWER(%s)
          AND LOWER(class_grade) = LOWER(%s)
          AND is_active = TRUE
          AND (LOWER(COALESCE(subject, 'All')) = ANY(%s) OR LOWER(COALESCE(subject, 'All')) = 'all')
          AND (%s = '' OR LOWER(COALESCE(batch, '')) = LOWER(%s))
        ORDER BY
            CASE WHEN LOWER(COALESCE(subject, 'All')) = ANY(%s) THEN 0 ELSE 1 END,
            CASE WHEN %s <> '' AND LOWER(COALESCE(batch, '')) = LOWER(%s) THEN 0 ELSE 1 END,
            created_at DESC
        LIMIT 1
        """,
        (
            board.strip(),
            class_grade.strip(),
            candidates,
            resolved_batch,
            resolved_batch,
            candidates,
            resolved_batch,
            resolved_batch,
        ),
    )
    row = cur.fetchone()
    return dict(row) if row else None
