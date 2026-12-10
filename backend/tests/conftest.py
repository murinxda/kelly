from pathlib import Path

import pytest
from sqlalchemy import Engine

from kelly.journal.queries import make_engine


@pytest.fixture
def engine() -> Engine:
    """An empty journal in memory."""
    return make_engine("sqlite://")


@pytest.fixture
def file_engine(tmp_path: Path) -> Engine:
    """An empty journal in a file: the API reads it from another thread, and an in-memory
    database is empty for any connection but the one that made it."""
    return make_engine(f"sqlite:///{tmp_path / 'journal.db'}")
