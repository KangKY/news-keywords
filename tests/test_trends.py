from datetime import date, timedelta

import pytest

from newsalert import trends
from newsalert.trends import FETCH_WEEKS, Naver, Product, Row, TrendError


def row(values, name="리투오"):
    weeks = [date(2026, 1, 5) + timedelta(weeks=i) for i in range(len(values))]
    return Row(Product(name, [name], "엘앤씨바이오"), weeks, values)


def test_changes_and_flags():
    hot = row([10, 10, 10, 10, 20])
    assert hot.wow == pytest.approx(1.0) and hot.vs4 == pytest.approx(1.0) and hot.flag == "🔥"
    rising = row([10, 11, 12, 13])
    assert rising.streak == 3 and rising.flag == "🔥"
    falling = row([20, 18, 17, 16, 15])
    assert falling.streak == -4 and falling.flag == "⚠️"
    flat = row([10, 10, 10, 10, 10])
    assert flat.streak == 0 and flat.flag == "•"


def test_tiny_volume_has_no_ratio():
    quiet = row([0, 0, 0, 0.5, 3])
    assert quiet.wow is None and quiet.vs4 is None


def test_week_range_ends_on_last_finished_sunday():
    start, end = trends.week_range(date(2026, 12, 28))  # 월요일
    assert end == date(2026, 12, 27) and start.weekday() == 0
    assert (end - start).days + 1 == FETCH_WEEKS * 7
    assert trends.week_range(date(2027, 1, 3))[1] == date(2026, 12, 27)  # 일요일엔 아직 안 끝난 주를 뺀다


class FakeSession:
    def __init__(self, status, body=None):
        self.status, self.body, self.sent = status, body, None

    def post(self, url, headers, json, timeout):
        self.sent = json
        status, body = self.status, self.body

        class Response:
            status_code = status

            def json(self):
                return body

        return Response()


def test_missing_weeks_become_zero_and_report_renders():
    start, end = trends.week_range(date(2026, 12, 28))
    body = {"results": [{"data": [{"period": (end - timedelta(days=6)).isoformat(), "ratio": 50}]}]}
    session = FakeSession(200, body)
    result = Naver("id", "key", session).weekly(Product("불닭", ["불닭"]), start, end)
    assert session.sent["timeUnit"] == "week" and len(result.values) == FETCH_WEEKS
    assert result.values[-1] == 50 and result.values[0] == 0
    text = trends.report([result])
    assert "불닭" in text and "12/21~12/27" in text


def test_error_hides_response_and_keys():
    session = FakeSession(401, {"secret": "SECRET-KEY"})
    with pytest.raises(TrendError) as caught:
        Naver("SECRET-ID", "SECRET-KEY", session).weekly(Product("불닭", ["불닭"]), date(2026, 1, 5), date(2026, 1, 11))
    assert "SECRET" not in str(caught.value) and "키가 잘못됨" in str(caught.value)


def test_products_file_is_valid_and_chart_draws(tmp_path):
    products, weeks = trends.load_products(trends.Path(__file__).parent.parent / "config" / "trends.yaml")
    assert products and 8 <= weeks <= FETCH_WEEKS
    png = trends.chart([row([float(i % 7) for i in range(FETCH_WEEKS)], p.name) for p in products[:5]], weeks)
    assert png.startswith(b"\x89PNG")


@pytest.mark.parametrize("body,expect", [
    ("products: []", "비어"),
    ("chart_weeks: 3\nproducts: [{name: a}]", "chart_weeks"),
    ("products: [{name: a, keywords: a}]", "keywords"),
])
def test_bad_products_file(tmp_path, body, expect):
    path = tmp_path / "t.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(TrendError, match=expect):
        trends.load_products(path)
