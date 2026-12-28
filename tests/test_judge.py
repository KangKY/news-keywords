import pytest
from conftest import make

from newsalert.judge import RuleJudge


@pytest.mark.parametrize("title,tier", [
    ("마이크로드릴 쇼티지 심화", "instant"),
    ("CCL 공급부족에 리드타임 급증", "instant"),
    ("Samsung to cut output of NAND as glut persists", "instant"),
    ("삼화콘덴서, MLCC 판가인상 시작", "digest"),
    ("낸드 이어 D램도 가격 하락", "digest"),
    ("D램 수출 급증", "digest"),
    ("양극재 공급 과잉 지속", "digest"),
    ("[특징주] HBM 쇼티지에 SK하이닉스 강세", "digest"),
    ("낸드 이어 D램 현물가 2개월 연속 하락세", "digest"),
    ("GDDR6 메모리 가격이 20% 인상되면서", "digest"),
    ("MLCC 리드타임 20주로 늘어", "digest"),
    ("DRAM contract prices rise again", "digest"),
    ("AI 반도체 학습용 데이터 부족", "weak"),
    ("HBM4 shortage looms as orders rise", "instant"),
    ("Samsung cuts DRAM production again", "instant"),
    ("GPU out of stock at major distributors", "instant"),
    ("Micron stock jumps on DRAM shortage", "digest"),
    ("SK하이닉스, HBM 공급 부족 우려 없다", "digest"),
    ("배터리 감산에 삼성, HBM 투자 확대", "digest"),
    ("Industrial foundries face coke shortage", "weak"),
    ("옴디아, D램 시장 전망", "weak"),
    ("반도체 업계 파운드리 인력 부족 호소", "weak"),
    ("HBM 품절 기념 할인 이벤트", "drop"),
    ("오늘의 날씨", "drop"),
    ("유투바이오부터 헬로우봇까지…지구홀딩스, 4개 자회사 승부수", "watch"),
    ("유투바이오, 사명 지구홀딩스로 변경", "watch"),
    ("[특징주] 지구홀딩스 HBM 쇼티지 수혜", "watch"),
])
def test_tiers(config, title, tier):
    assert RuleJudge(config).judge(make(title)).tier == tier


def test_sources(config):
    judge = RuleJudge(config)
    assert judge.judge(make("HBM 쇼티지", source="Naver Blog")).tier == "drop"
    assert judge.judge(make("DRAM shortage", source="TIKR.com")).tier == "digest"


def test_item_only_search_needs_a_signal_in_title(config):
    judge = RuleJudge(config)
    assert judge.judge(make("펠리클 신공장 착공", signal_query=False)).tier == "drop"
    verdict = judge.judge(make("펠리클 품귀", signal_query=False))
    assert verdict.tier == "instant"
    assert verdict.items == ["소재 > 펠리클"]
    assert "에프에스티" in verdict.stocks


@pytest.mark.parametrize("title,signal,section", [
    ("올리브영서 선크림 판매 1위", "순위·입점", "소비재"),
    ("불닭 美 코스트코 입점", "순위·입점", "소비재"),
    ("리쥬란 품절 대란에 파마리서치 증설", "흥행", "소비재"),
    ("Buldak ramen goes viral in Europe", "흥행", "소비재"),
    ("휴젤 톡신 FDA 허가", "수출·허가", "소비재"),
    ("D램 업황 회복세 뚜렷", "반등", ""),
    ("NAND prices rebound as inventory clears", "반등", ""),
])
def test_consumer_and_rebound_signals_go_to_digest(config, title, signal, section):
    verdict = RuleJudge(config).judge(make(title))
    assert verdict.tier == "digest"
    assert signal in verdict.signals
    assert verdict.section == section


def test_consumer_query_keeps_its_section_without_item_in_title(config):
    article = make("신규 브랜드, 올리브영 입점")
    article.section = "소비재"
    verdict = RuleJudge(config).judge(article)
    assert verdict.tier == "weak" and verdict.section == "소비재"


@pytest.mark.parametrize("title", ["오픈소스 AI 모델 공개", "울타리 공사 완판", "낫포유, 신라면세점 입점"])
def test_consumer_terms_do_not_hit_unrelated_words(config, title):
    assert RuleJudge(config).judge(make(title)).section == ""
