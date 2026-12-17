from datetime import timedelta
from email.utils import format_datetime

import requests
from conftest import NOW

from newsalert import fetch as module
from newsalert.fetch import fetch_all, parse_feed
from newsalert.models import Query

Q = Query("https://example.test/rss", True)


def feed(title="HBM 부족 - 디일렉", source="디일렉", age=1, link="https://a.test/1"):
    date = format_datetime(NOW - timedelta(hours=age))
    return (
        f"<rss><channel><item><title>{title}</title><link>{link}</link><pubDate>{date}</pubDate>"
        f"<source url='x'>{source}</source></item></channel></rss>"
    ).encode()


def test_source_suffix_is_removed():
    [article] = parse_feed(feed(), Q, NOW)
    assert (article.title, article.source) == ("HBM 부족", "디일렉")


def test_old_or_unsafe_items_are_skipped():
    assert parse_feed(feed(age=48), Q, NOW) == []
    assert parse_feed(feed(link="javascript:alert(1)"), Q, NOW) == []


class Session:
    def __init__(self, *replies):
        self.replies, self.headers = list(replies), {}

    def get(self, url, timeout):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        response = requests.Response()
        response.status_code, response._content = reply
        return response


def test_failures_do_not_stop_the_rest():
    session = Session(
        requests.ConnectionError(), (503, b""), (200, b"<html>consent</html>"), (200, b"not xml"), (200, feed())
    )
    articles, failed = fetch_all([Q] * 5, NOW, delay=0, session=session)
    assert (len(articles), failed) == (1, 4)


def test_rate_limit_is_retried_a_limited_number_of_times(monkeypatch):
    waits = []
    monkeypatch.setattr(module.time, "sleep", waits.append)
    session = Session((429, b""), (200, feed()), *[(429, b"")] * 6)
    articles, failed = fetch_all([Q] * 5, NOW, delay=0, session=session)
    assert (len(articles), failed) == (1, 4)
    assert waits.count(module.RETRY_WAIT) == module.MAX_RETRIES


def test_slow_feed_stops_at_the_time_limit(monkeypatch):
    clock = iter([0, 1, module.TIME_LIMIT + 1])
    monkeypatch.setattr(module.time, "monotonic", lambda: next(clock))
    articles, failed = fetch_all([Q] * 5, NOW, delay=0, session=Session((200, feed())))
    assert (len(articles), failed) == (1, 4)
