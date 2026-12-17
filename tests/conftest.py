from datetime import datetime, timezone
from pathlib import Path

import pytest

from newsalert.config import load_config
from newsalert.models import Article

NOW = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)  # 12:00 KST


@pytest.fixture
def config():
    return load_config(Path(__file__).parent.parent / "config" / "keywords.yaml")


def make(title, source="전자신문", signal_query=True, published=NOW):
    return Article(title, source, "https://news.google.com/rss/articles/x?a=1&b=2", published, signal_query)
