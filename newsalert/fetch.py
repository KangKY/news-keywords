"""Google News RSS 수집."""
from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from .models import Article, Query

log = logging.getLogger(__name__)
MAX_AGE = timedelta(hours=36)
MAX_RETRIES = 3  # 실행당 속도 제한(429) 재시도 횟수
RETRY_WAIT = 20
TIME_LIMIT = 360  # 초. 느려도 작업 제한 시간 전에 전송과 저장까지 마치기 위한 상한


def parse_feed(body: bytes, query: Query, now: datetime) -> list[Article]:
    root = ET.fromstring(body)
    if root.tag != "rss":
        raise ValueError("RSS가 아닌 응답")
    articles = []
    for node in root.iter("item"):
        title = " ".join((node.findtext("title") or "").split())
        source = " ".join((node.findtext("source") or "").split())
        link = node.findtext("link") or ""
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3].rstrip()
        try:
            published = parsedate_to_datetime(node.findtext("pubDate") or "")
        except ValueError:
            continue
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        if not title or not link.startswith("https://") or now - published > MAX_AGE:
            continue
        articles.append(Article(title, source, link, published, query.has_signal, query.section))
    return articles


def fetch_all(
    queries: list[Query], now: datetime, delay: float = 2.5, session: requests.Session | None = None
) -> tuple[list[Article], int]:
    """(기사 목록, 실패한 요청 수). 일부가 실패해도 나머지는 계속한다."""
    session = session or requests.Session()
    session.headers["User-Agent"] = "Mozilla/5.0 (compatible; news-keywords/1.0)"
    articles, failed, retries = [], 0, MAX_RETRIES
    started = time.monotonic()
    for n, query in enumerate(queries, 1):
        if time.monotonic() - started > TIME_LIMIT:
            log.warning("시간이 오래 걸려 남은 검색 %d건을 건너뜁니다", len(queries) - n + 1)
            failed += len(queries) - n + 1
            break
        if n > 1:
            time.sleep(delay)
        try:
            response = session.get(query.url, timeout=20)
            if response.status_code == 429 and retries:
                retries -= 1
                time.sleep(RETRY_WAIT)
                response = session.get(query.url, timeout=20)
            response.raise_for_status()
            found = parse_feed(response.content, query, now)
        except (requests.RequestException, ET.ParseError, ValueError) as e:
            failed += 1
            status = getattr(getattr(e, "response", None), "status_code", "")
            log.warning("수집 실패 %d/%d: %s %s", n, len(queries), type(e).__name__, status)
            continue
        if len(found) >= 100:
            log.warning("검색 %d/%d: 결과가 100건에서 잘렸을 수 있음", n, len(queries))
        articles += found
    return articles, failed
