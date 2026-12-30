from datetime import date, timedelta
from pathlib import Path

import pytest

from newsalert import state as store
from newsalert import trends
from newsalert.trends import FETCH_WEEKS, Candidate, Naver, Row, TrendError

OPTIONS = Path(__file__).parent.parent / "config" / "trends.yaml"
TODAY = date(2026, 12, 28)  # 월요일


def candidate(name="수디"):
    return Candidate(name, 1, f"{name}, 왓슨스 입점", "https://news.google.com/x", [])


def row(values, share=50.0):
    weeks = [date(2026, 1, 5) + timedelta(weeks=i) for i in range(len(values))]
    return Row(candidate(), weeks, values, share)


def state_with(*titles, section="소비재"):
    state = store.empty()
    for n, title in enumerate(titles):
        state["groups"][str(n)] = {"section": section, "link": "https://news.google.com/x"}
        state["articles"][str(n)] = {"title": title, "group": str(n)}
    return state


def names(config, *titles, **kw):
    return {c.name for c in trends.candidates(state_with(*titles, **kw), config, trends.load_options(OPTIONS))}


def test_rising_and_fresh():
    assert row([10, 10, 10, 10, 20]).rising
    assert row([10, 10.5, 11, 12]).streak == 3
    assert not row([10, 10, 10, 10, 10]).rising
    assert not row([20, 18, 17, 16, 15]).rising
    assert not row([0] * 10).rising
    assert row([0] * 10 + [50]).rising  # 전에 검색이 없던 이름
    assert row([1] * 20 + [80, 100]).fresh and not row([90] * 20 + [80, 100]).fresh


def test_names_come_from_title_start_and_quotes(config):
    assert names(config, "엘로엘, 미국 코스트코 입점") == {"엘로엘"}
    assert names(config, "[신상] 대원제약 '대원헬스', 다이소 입점") == {"대원헬스"}
    assert names(config, "화장품신문 (Beautynury.com) :: 카오 ‘큐렐’ 美 ‘코스트코’ 입점") == {"큐렐"}
    assert names(config, "에몬트(E:MNT), 인천공항 면세점 입점") == {"에몬트"}


@pytest.mark.parametrize("title", [
    "올리브영, 매출 증가",  # 유통사
    "농심, 라면 판매 호조",  # 관련 종목
    "'불닭' 품절 대란",  # 품목어
    "“가성비 소비자 잡자”…다이소 향하는 제약사들",
    "Buldak, 'Spicy' ramen goes viral",
])
def test_known_names_and_phrases_are_not_candidates(config, title):
    assert names(config, title) <= {"가성비 소비자 잡자"}


def test_only_consumer_stories_are_used(config):
    assert names(config, "엘로엘, 미국 코스트코 입점", section="") == set()


def test_articles_about_one_name_are_counted_together(config):
    found = trends.candidates(state_with("엘로엘, 코스트코 입점", "엘로엘, 美 진출"), config, trends.load_options(OPTIONS))
    assert [(c.name, c.count) for c in found] == [("엘로엘", 2)]


def test_week_range_ends_on_last_finished_sunday():
    start, end = trends.week_range(TODAY)
    assert end == date(2026, 12, 27) and start.weekday() == 0
    assert (end - start).days + 1 == FETCH_WEEKS * 7
    assert trends.week_range(date(2027, 1, 3))[1] == date(2026, 12, 27)  # 일요일엔 아직 안 끝난 주를 뺀다


class FakeSession:
    """이름별 최근 주들의 값을 돌려준다. 기준 검색어는 늘 100."""

    def __init__(self, series=None, status=200):
        self.series, self.status, self.calls = series or {}, status, 0

    def post(self, url, headers, json, timeout):
        self.calls += 1
        start = date.fromisoformat(json["startDate"])
        name = json["keywordGroups"][0]["keywords"][0]
        values = self.series.get(name, [])
        periods = [(start + timedelta(weeks=i)).isoformat() for i in range(FETCH_WEEKS)]
        data = [{"period": p, "ratio": v} for p, v in zip(periods[-len(values):], values)] if values else []
        body = {"results": [{"data": data}, {"data": [{"period": p, "ratio": 100} for p in periods]}]}

        class Response:
            status_code = self.status

            def json(self):
                return body

        return Response()


def test_build_reports_only_names_with_growing_search(config):
    state = state_with("수디, 왓슨스 입점", "엘로엘, 코스트코 입점", "낫포유, 매장 확대")
    session = FakeSession({"수디": [10, 10, 10, 10, 30], "엘로엘": [30] * 6, "낫포유": [0.1, 0.1, 0.1, 0.1, 0.5]})
    text, image = trends.build(OPTIONS, config, state, Naver("id", "key", session), TODAY)
    assert "<b>수디</b>" in text and "+200%" in text and "12/21~12/27" in text
    assert "<b>엘로엘</b>" not in text  # 늘지 않음
    assert "<b>낫포유</b>" not in text  # 검색이 너무 적음
    assert "3개 중" in text and image.startswith(b"\x89PNG")


def test_quiet_week_sends_text_only(config):
    text, image = trends.build(OPTIONS, config, store.empty(), Naver("id", "key", FakeSession()), TODAY)
    assert "이름이 없습니다" in text and image is None


def test_error_hides_keys_and_stops_early(config):
    state = state_with(*(f"브랜드{c}, 매장 확대" for c in "가나라마바사아자차카"))
    session = FakeSession(status=401)
    with pytest.raises(TrendError) as caught:
        trends.build(OPTIONS, config, state, Naver("SECRET-ID", "SECRET-KEY", session), TODAY)
    assert "SECRET" not in str(caught.value) and "키가 잘못됨" in str(caught.value)
    assert session.calls == 5


@pytest.mark.parametrize("body,expect", [
    ("chart_weeks: 26", "benchmark"),
    ("chart_weeks: 3\nbenchmark: a", "chart_weeks"),
    ("products: []\nbenchmark: a", "모르는 항목"),
    ("benchmark: a\nignore: b", "ignore"),
])
def test_bad_options_file(tmp_path, body, expect):
    path = tmp_path / "t.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(TrendError, match=expect):
        trends.load_options(path)
