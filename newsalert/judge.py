"""기사 판정. B안(LLM)은 Judge와 같은 모양의 클래스를 새로 만들어 끼운다."""
from __future__ import annotations

from typing import Protocol

from .config import Config, compile_terms
from .models import DIGEST, DROP, INSTANT, WATCH, WEAK, Article, Verdict


class Judge(Protocol):
    def judge(self, article: Article) -> Verdict: ...


class RuleJudge:
    def __init__(self, config: Config):
        self.config = config
        filters = config.filters
        self.ignore = compile_terms(filters["ignore_phrases"])
        self.exclude = compile_terms(filters["exclude"])
        self.digest_only = compile_terms(filters["digest_only_phrases"])
        self.blocked = {s.casefold() for s in filters["block_sources"]}
        self.digest_sources = {s.casefold() for s in filters["digest_only_sources"]}

    def judge(self, article: Article) -> Verdict:
        title = self.ignore.sub(" | ", article.title) if self.ignore else article.title
        signals = [s for s in self.config.signals if s.pattern.search(title)]
        items = [i for i in self.config.items if i.pattern.search(title)]
        verdict = Verdict(
            DROP,
            [s.name for s in signals],
            [i.label for i in items],
            list(dict.fromkeys(stock for i in items for stock in i.stocks)),
            [w.name for w in self.config.watch if w.pattern.search(title)],
        )
        # 품목이 모두 같은 칸(소비재 등)이면 그 칸으로, 품목이 없으면 검색한 품목군의 칸으로
        sections = {i.section for i in items}
        verdict.section = sections.pop() if len(sections) == 1 else ("" if items else article.section)
        source = article.source.casefold()
        if source in self.blocked:
            verdict.reason = "차단 매체"
            return verdict
        if self.exclude and self.exclude.search(title):
            verdict.reason = "제외어"
            return verdict
        if signals and items:
            verdict.tier = DIGEST
            # 묶음 전용 품목이 섞이면 신호가 어느 품목 얘기인지 모호하다 ("배터리 감산에 삼성, HBM 투자")
            if not any(s.instant for s in signals) or not all(i.instant for i in items):
                verdict.reason = "묶음 전용 신호어·품목군"
            elif source in self.digest_sources or (self.digest_only and self.digest_only.search(title)):
                verdict.reason = "주가 해설류"
            else:
                verdict.tier, verdict.reason = INSTANT, "제목에 신호어+품목어"
        elif article.from_signal_query and (signals or items):
            verdict.tier, verdict.reason = WEAK, "검색에만 걸림"
        else:
            verdict.reason = "신호 없음"
        if verdict.watch and verdict.tier != INSTANT:
            # 관심 기업 기사는 신호어가 없어도 묶음 알림의 관심 기업 칸으로 모은다
            verdict.tier, verdict.reason = WATCH, "관심 기업"
        return verdict
