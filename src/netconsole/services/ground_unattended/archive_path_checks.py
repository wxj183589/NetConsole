"""Low-level path predicate for the existing Ground archive/retention guards."""

from pathlib import Path


def is_junction_or_unreadable(path: Path) -> bool:
    checker = getattr(path, "is_junction", None)
    try:
        return bool(checker()) if callable(checker) else False
    except OSError:
        return True
