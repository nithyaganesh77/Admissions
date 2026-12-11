"""
Shared WhatsApp Batch Group Directory matching helpers.
Supports separate active groups per (board, class_grade, subject, batch)
including Physics, Mathematics, Both, All, and distinct academic years.
"""
from __future__ import annotations

import re
from typing import Any

from api.config import get_settings
from integrations.google_contacts import _derive_subject_code, _short_year

_YEAR_RANGE_RE = re.compile(r"^(?:20)?(\d{2})\s*[-/]\s*(?:20)?(\d{2})$")

_BOARD_ALIAS_GROUPS: dict[str, tuple[str, list[str]]] = {
    "cbse": ("CBSE", ["cbse"]),
    "icse": ("ICSE", ["icse"]),
    "isc": ("ISC", ["isc"]),
    "tn_state": (
        "TN_State",
        ["tn_state", "state board", "stateboard", "state_board", "tn state", "tamil nadu state board"],
    ),
    "state board": (
        "TN_State",
        ["tn_state", "state board", "stateboard", "state_board", "tn state", "tamil nadu state board"],
    ),
    "stateboard": (
        "TN_State",
        ["tn_state", "state board", "stateboard", "state_board", "tn state", "tamil nadu state board"],
    ),
    "state_board": (
        "TN_State",
        ["tn_state", "state board", "stateboard", "state_board", "tn state", "tamil nadu state board"],
    ),
    "tn state": (
        "TN_State",
        ["tn_state", "state board", "stateboard", "state_board", "tn state", "tamil nadu state board"],
    ),
    "tamil nadu state board": (
        "TN_State",
        ["tn_state", "state board", "stateboard", "state_board", "tn state", "tamil nadu state board"],
    ),
}


def normalize_board_name(board: str | None) -> str:
    """Normalize GenieCampus board variants (e.g. 'State Board', 'Stateboard') into canonical labels."""
    clean = " ".join(str(board or "").strip().split())
    if not clean:
        return ""
    entry = _BOARD_ALIAS_GROUPS.get(clean.lower())
    return entry[0] if entry else clean


def board_candidates(board: str | None) -> list[str]:
    """Return lowercase board aliases so group_directory lookups match GenieCampus board variants."""
    clean = " ".join(str(board or "").strip().split())
    if not clean:
        return []
    low = clean.lower()
    entry = _BOARD_ALIAS_GROUPS.get(low)
    if entry:
        return list(entry[1])
    return [low]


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
    """
    Normalize academic year / batch into short form like '26-27'.
    Always prefers explicit academic_year_from/to, accepts year-range strings in
    batch/academic_year, ignores non-year labels such as 'Regular Batch', and falls
    back to Settings.default_academic_batch.
    """
    y1 = _short_year(academic_year_from)
    y2 = _short_year(academic_year_to)
    if y1 and y2:
        return f"{y1}-{y2}"

    for candidate in (academic_year, batch):
        raw = str(candidate or "").strip()
        if not raw:
            continue
        m = _YEAR_RANGE_RE.match(raw)
        if m:
            return f"{m.group(1)}-{m.group(2)}"

    default_batch = str(get_settings().default_academic_batch or "26-27").strip()
    m_def = _YEAR_RANGE_RE.match(default_batch)
    if m_def:
        return f"{m_def.group(1)}-{m_def.group(2)}"
    return default_batch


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
    b_candidates = board_candidates(board) or [board.strip().lower()]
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
        WHERE LOWER(board) = ANY(%s)
          AND LOWER(class_grade) = LOWER(%s)
          AND is_active = TRUE
          AND COALESCE(group_invite_link, '') ~* '^https://chat\\.whatsapp\\.com/[A-Za-z0-9_-]{6,}'
          AND NOT (COALESCE(group_invite_link, '') ~* '^https://chat\\.whatsapp\\.com/Invite[0-9]*$')
          AND (LOWER(COALESCE(subject, 'All')) = ANY(%s) OR LOWER(COALESCE(subject, 'All')) = 'all')
          AND (%s = '' OR LOWER(COALESCE(batch, '')) = LOWER(%s))
        ORDER BY
            CASE WHEN LOWER(COALESCE(subject, 'All')) = ANY(%s) THEN 0 ELSE 1 END,
            CASE WHEN %s <> '' AND LOWER(COALESCE(batch, '')) = LOWER(%s) THEN 0 ELSE 1 END,
            created_at DESC
        LIMIT 1
        """,
        (
            b_candidates,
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
