"""Stop AI agents and retries from doing the same action twice."""

from .core import NOT_FOUND, once
from .errors import UnknownOutcome
from .store import Record, SQLiteStore

__version__ = "0.1.0"
__all__ = ["NOT_FOUND", "Record", "SQLiteStore", "UnknownOutcome", "once"]
