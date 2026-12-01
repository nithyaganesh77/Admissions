from contextlib import contextmanager
from typing import Generator
import psycopg
from psycopg.rows import dict_row
from api.config import get_settings


@contextmanager
def get_db_conn() -> Generator[psycopg.Connection, None, None]:
    """Yield a PostgreSQL connection with dict_row factory and automatic commit/rollback."""
    settings = get_settings()
    conn = psycopg.connect(settings.database_url, row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
