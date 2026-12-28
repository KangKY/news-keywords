from urllib.parse import parse_qs, urlparse

import pytest

from newsalert.config import MAX_QUERIES, ConfigError, compile_terms, load_config


@pytest.mark.parametrize("term,text,hit", [
    ("공급 부족", "D램 공급부족 심화", True),
    ("CCL", "CCL이 부족하다", True),
    ("CCL", "ACCLAIM", False),
    ("shortage", "Chip Shortages loom", True),
    ("GPU", "GPUs sold out", True),
    ("sold out", "HBM sold-out", True),
    ("DDR5", "LPDDR5 출하", False),
    ("glut", "gluten free", False),
    ("ESS", "business", False),
])
def test_terms(term, text, hit):
    assert bool(compile_terms([term]).search(text)) is hit


def test_queries_fit_limits(config):
    queries = config.build_queries()
    assert len(queries) <= MAX_QUERIES
    for query in queries:
        text = parse_qs(urlparse(query.url).query)["q"][0]
        assert text.endswith("when:1d")
        assert len(text.replace(" OR ", " ").split()) <= 26  # 길면 구글이 결과를 조용히 빼 버린다


@pytest.mark.parametrize("body,expect", [
    ("", "비어"),
    ("signals: [a\ngroups:", "줄 근처"),
    ("settings: {digest_hour: 25}", "digest_hour"),
    ("settings: {digest_hr: 8}", "모르는 항목"),
    ("signals:\n  - {name: 감산, instant: yep, search: true, ko: [감산]}", "true 또는 false"),
    ("signals:\n  - {name: 감산, instant: true, search: true, ko: 감산}", "목록"),
    ("signals:\n  - {name: 감산, instant: true, search: true, ko: ['-']}", "글자가 없는"),
])
def test_bad_config_is_explained(tmp_path, body, expect):
    path = tmp_path / "k.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError, match=expect):
        load_config(path)


def test_consumer_groups_search_only_their_own_signals(config):
    queries = config.build_queries()
    text = lambda q: parse_qs(urlparse(q.url).query)["q"][0]
    consumer = [q for q in queries if q.section == "소비재"]
    # 다이소만 품목어로 검색하고(제목에서 신호어 확인) 나머지는 신호어를 함께 넣는다
    assert consumer and [text(q) for q in consumer if not q.has_signal] == ["(다이소) when:1d"]
    assert all("입점" not in text(q) and "Sephora" not in text(q) for q in queries if not q.section)
    assert any("입점" in text(q) for q in consumer)
    assert all("쇼티지" not in text(q) for q in consumer)


@pytest.mark.parametrize("extra,expect", [
    ("search_signals: [없는신호]", "없는 신호어"),
    ("section: [소비재]", "section"),
])
def test_bad_group_options(tmp_path, extra, expect):
    body = (
        "signals:\n  - {name: 품절, instant: true, search: true, ko: [품절]}\n"
        f"groups:\n  - name: 뷰티\n    instant: false\n    search: signal\n    {extra}\n"
        "    items:\n      - {name: 화장품, ko: [화장품]}\n"
    )
    path = tmp_path / "k.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError, match=expect):
        load_config(path)
