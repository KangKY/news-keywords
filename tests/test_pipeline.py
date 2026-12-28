from datetime import timedelta

import pytest
from conftest import NOW, make

from newsalert import __main__ as cli
from newsalert import pipeline
from newsalert import state as store
from newsalert.judge import RuleJudge
from newsalert.telegram import BadMessage, TelegramError

TOPICS = ["HBM", "마이크로드릴", "펠리클", "MLCC", "유리기판", "포토레지스트", "테스트 소켓", "광모듈", "웨이퍼", "파운드리"]


def step(state, config, articles, now=NOW):
    """한 번 실행하고 (즉시 알림, 나머지 메시지)를 돌려준다."""
    pipeline.collect(state, config, articles, RuleJudge(config), now)
    pipeline.queue_instants(state, config, now)
    pipeline.queue_digest(state, config, now)
    texts = [m["text"] for m in state["outbox"]]
    state["outbox"] = []
    return [t for t in texts if t.startswith("🚨")], [t for t in texts if not t.startswith("🚨")]


@pytest.fixture
def state():
    return {**store.empty(), "last_digest": "2026-12-16"}


def test_same_story_alerts_once_and_count_shows_in_next_digest(state, config):
    first, _ = step(state, config, [
        make("삼성전자, 낸드 감산 돌입…업황 회복 기대"),
        make("삼성전자 낸드 감산 돌입, 업황 회복 기대감", source="매일경제"),
    ])
    assert len(first) == 1 and "외 1건" in first[0]
    later = make("삼성전자 낸드 감산 돌입…업황 회복되나", source="한국경제")
    again, _ = step(state, config, [later, later], NOW + timedelta(hours=3))
    assert again == []
    _, [digest] = step(state, config, [], NOW + timedelta(hours=20))
    assert "어제까지 즉시 알림 1건" in digest and "— 3건" in digest
    _, [after] = step(state, config, [], NOW + timedelta(hours=44))
    assert "새로 잡힌 기사가 없습니다" in after


def test_different_items_are_not_merged(state, config):
    alerts, _ = step(state, config, [make("MLCC 공급 부족 심화"), make("펠리클 공급 부족 심화")])
    assert len(alerts) == 2


def test_limits_then_digest_without_midnight_burst(state, config):
    config.settings.update(max_instant_per_run=4, max_instant_per_day=6)
    articles = [make(f"{topic} 쇼티지", source=f"매체{n}") for n, topic in enumerate(TOPICS)]
    assert len(step(state, config, articles)[0]) == 4
    assert len(step(state, config, articles, NOW + timedelta(minutes=30))[0]) == 2
    assert step(state, config, articles, NOW + timedelta(hours=13)) == ([], [])  # 다음 날 01:00
    _, parts = step(state, config, [], NOW + timedelta(hours=20))
    assert sum(part.count("— 공급 부족 ·") for part in parts) == 4


def test_weak_story_upgrades_to_instant_even_after_digest(state, config):
    step(state, config, [make("SK하이닉스 HBM 내년 생산 계획 발표")])
    step(state, config, [], NOW + timedelta(hours=20))
    stronger = make("SK하이닉스 HBM 내년 생산 계획 발표…품절", source="B")
    alerts, _ = step(state, config, [stronger], NOW + timedelta(hours=21))
    assert len(alerts) == 1


def test_digest_once_a_day_after_eight(config):
    state = store.empty()
    early = NOW - timedelta(hours=5)  # 07:00 KST
    assert step(state, config, [], early)[1] == []
    assert len(step(state, config, [], early + timedelta(hours=1))[1]) == 1
    assert step(state, config, [], early + timedelta(hours=2))[1] == []


def test_flush_keeps_unsent_and_never_repeats_sent(tmp_path):
    state, path, sent, failed = store.empty(), tmp_path / "s.json", [], []
    for text in "abc":
        pipeline.enqueue(state, text)

    def flaky(text):
        if text == "b" and not failed:
            failed.append(text)
            raise TelegramError("끊김")
        sent.append(text)

    assert pipeline.flush(state, flaky, lambda: store.save(path, state), NOW) is False
    state = store.load(path)
    assert pipeline.flush(state, flaky, lambda: store.save(path, state), NOW) is True
    assert sent == ["a", "b", "c"] and store.load(path)["outbox"] == []


def test_rejected_messages_are_kept_until_delivery_works(state, config):
    pipeline.collect(state, config, [make("HBM 쇼티지")], RuleJudge(config), NOW)
    pipeline.queue_instants(state, config, NOW)

    def refuse(text):
        raise TelegramError("chat not found")

    for _ in range(10):
        assert pipeline.flush(state, refuse, lambda: None, NOW) is False
    sent = []
    assert pipeline.flush(state, sent.append, lambda: None, NOW) is True
    assert len(sent) == 1 and "HBM" in sent[0]


def test_backlog_after_outage_arrives_as_one_message(state, config):
    articles = [make(f"{topic} 쇼티지", source=f"매체{n}") for n, topic in enumerate(TOPICS)]
    for minutes in (0, 30, 60):  # 전송이 막힌 동안에도 편지함은 실행당 상한을 넘지 않는다
        now = NOW + timedelta(minutes=minutes)
        pipeline.collect(state, config, articles, RuleJudge(config), now)
        pipeline.queue_instants(state, config, now)
    assert len(state["outbox"]) == 8
    sent = []
    assert pipeline.flush(state, sent.append, lambda: None, NOW + timedelta(hours=12)) is True
    assert len(sent) == 1 and "늦어진 알림 8건" in sent[0]


def test_rejected_message_is_set_aside_and_the_rest_go_out():
    state, sent = store.empty(), []
    pipeline.enqueue(state, "bad")
    pipeline.enqueue(state, "good")

    def send(text):
        if text == "bad":
            raise BadMessage("거절")
        sent.append(text)

    assert pipeline.flush(state, send, lambda: None, NOW) is False
    assert sent == ["good"] and state["outbox"] == []
    assert [m["text"] for m in state["rejected"]] == ["bad"]


def test_unsent_late_parts_still_count_against_the_run_limit(state, config):
    articles = [make(f"{topic} 쇼티지", source=f"매체{n}") for n, topic in enumerate(TOPICS)]
    pipeline.collect(state, config, articles, RuleJudge(config), NOW)
    pipeline.queue_instants(state, config, NOW)

    def refuse(text):
        raise TelegramError("끊김")

    later = NOW + timedelta(hours=12)
    pipeline.flush(state, refuse, lambda: None, later)
    assert state["outbox"] and all(m["instant_at"] for m in state["outbox"])


def test_run_limit_at_digest_time_defers_to_next_run(config):
    config.settings.update(max_instant_per_run=4)
    state, morning = store.empty(), NOW - timedelta(hours=4)  # 08:00 KST
    articles = [make(f"{topic} 쇼티지", source=f"매체{n}", published=morning) for n, topic in enumerate(TOPICS)]
    alerts, [digest] = step(state, config, articles, morning)
    assert len(alerts) == 4 and "쇼티지" not in digest
    assert len(step(state, config, articles, morning + timedelta(minutes=30))[0]) == 4
    assert len(step(state, config, articles, morning + timedelta(minutes=60))[0]) == 2


def test_different_companies_are_not_merged(state, config):
    alerts, _ = step(state, config, [make("삼성전자 HBM 공급 부족"), make("SK하이닉스 HBM 공급 부족")])
    assert len(alerts) == 2


def test_follow_up_within_a_week_is_not_alerted_again(state, config):
    step(state, config, [make("원익IPS 평택 공장 화재로 반도체 장비 가동 중단")])
    later = make("원익IPS 평택 공장 화재, 반도체 장비 가동 중단 장기화", source="한국경제")
    assert step(state, config, [later], NOW + timedelta(days=4))[0] == []


def test_collect_then_send_survives_a_lost_runner(tmp_path, monkeypatch):
    """수집 후 저장된 상태만 있으면 다른 실행 환경에서도 한 번만 보낸다."""
    path, sent = tmp_path / "s.json", []
    monkeypatch.setattr(cli, "fetch_all", lambda queries, now: ([make("HBM 쇼티지", published=now)], 0))
    config_path = cli.ROOT / "config" / "keywords.yaml"
    assert cli.run(config_path, path, None) == 0
    assert any("HBM" in m["text"] for m in store.load(path)["outbox"])
    assert cli.run(config_path, path, sent.append, collecting=False) == 0
    count = len(sent)
    assert cli.run(config_path, path, sent.append) == 0
    assert count >= 1 and len(sent) == count


def test_fetch_failure_notice_once_and_recovery():
    state = store.empty()
    for _ in range(5):
        assert pipeline.note_fetch(state, 0, 0, 40) is False
    assert len(state["outbox"]) == 1
    assert pipeline.note_fetch(state, 10, 1, 40) is True
    assert len(state["outbox"]) == 2


def test_broken_config_notifies_once(tmp_path):
    bad, path, sent = tmp_path / "k.yaml", tmp_path / "s.json", []
    bad.write_text("signals: [", encoding="utf-8")
    assert cli.run(bad, path, sent.append) == 1
    assert cli.run(bad, path, sent.append) == 1
    assert len(sent) == 1 and "설정 파일" in sent[0]


@pytest.mark.parametrize("body", ["{", "{}", "[]"])
def test_corrupt_state_is_not_silently_reset(tmp_path, body):
    path = tmp_path / "s.json"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        store.load(path)


def test_prune_keeps_seven_days(state, config):
    step(state, config, [make("HBM 쇼티지")])
    store.prune(state, NOW + timedelta(days=6))
    assert state["articles"] and state["groups"]
    store.prune(state, NOW + timedelta(days=8))
    assert not state["articles"] and not state["groups"]


def test_watched_company_gets_its_own_digest_section(config):
    state = store.empty()
    morning = NOW - timedelta(hours=4)  # 08:00 KST
    news = [make("지구홀딩스, 운영형 지주사 전환", signal_query=False, published=morning), make("D램 가격 하락 전망", published=morning)]
    alerts, [digest] = step(state, config, news, morning)
    assert alerts == []
    assert digest.index("관심 기업") < digest.index("지구홀딩스, 운영형") < digest.index("신호어+품목어") < digest.index("D램 가격")


def test_consumer_stories_get_their_own_digest_section(config):
    state = store.empty()
    morning = NOW - timedelta(hours=4)  # 08:00 KST
    news = [make("리쥬란 품절 대란", published=morning), make("D램 가격 하락 전망", published=morning),
            make("옴디아, D램 시장 전망 보고서", published=morning), make("신규 브랜드 입점", published=morning)]
    news[-1].section = "소비재"  # 소비재 검색에서 온 기사
    alerts, [digest] = step(state, config, news, morning)
    assert alerts == []
    assert digest.index("신호어+품목어") < digest.index("D램 가격") < digest.index("소비재") < digest.index("리쥬란")
    assert digest.index("리쥬란") < digest.index("참고") < digest.index("옴디아")
    assert "신규 브랜드" not in digest  # 소비재는 신호어만 있는 기사를 싣지 않는다
