from pathlib import Path
def edit(path,*pairs):
    p=Path(path);s=p.read_text(encoding='utf-8')
    for a,b in pairs:
        assert s.count(a)==1,(path,s.count(a),a); s=s.replace(a,b)
    p.write_text(s,encoding='utf-8',newline='\n')
edit('newsalert/models.py',
('WEAK = "weak"','WATCH = "watch"  # 묶음 알림 (관심 기업)\nWEAK = "weak"'),
('    stocks: list[str] = field(default_factory=list)\n','    stocks: list[str] = field(default_factory=list)\n    watch: list[str] = field(default_factory=list)  # 제목에 나온 관심 기업\n'))
edit('newsalert/config.py',
('    "digest_max_weak": 10,\n','    "digest_max_weak": 10,\n    "digest_max_watch": 15,\n'),
('''@dataclass
class Config:''','''@dataclass
class Watch:
    name: str
    ko: list[str]
    en: list[str]

    def __post_init__(self):
        self.pattern = compile_terms(self.ko + self.en)


@dataclass
class Config:'''),
('''    filters: dict[str, list[str]]
''','''    filters: dict[str, list[str]]
    watch: list[Watch]
'''),
('''        return queries
''','''            for company in self.watch:
                if getattr(company, lang):
                    queries.append(_query(_any(getattr(company, lang)[:SEARCH_TERMS]), lang, False))
        return queries
'''),
('''    config = Config(settings, signals, items, group_search, filters)''','''    watch = []
    for entry in raw.get("watch") or []:
        if not isinstance(entry, dict) or not entry.get("name"):
            raise ConfigError("watch: name이 없는 항목이 있습니다")
        ko, en = _terms(entry, f"관심 기업 '{entry['name']}'")
        watch.append(Watch(str(entry["name"]), ko, en))

    config = Config(settings, signals, items, group_search, filters, watch)'''))
edit('newsalert/judge.py',
('from .models import DIGEST, DROP, INSTANT, WEAK, Article, Verdict','from .models import DIGEST, DROP, INSTANT, WATCH, WEAK, Article, Verdict'),
('''            list(dict.fromkeys(stock for i in items for stock in i.stocks)),
        )''','''            list(dict.fromkeys(stock for i in items for stock in i.stocks)),
            [w.name for w in self.config.watch if w.pattern.search(title)],
        )'''),
('''        elif article.from_signal_query and (signals or items):''','''        if verdict.watch and verdict.tier not in (INSTANT, DROP) or verdict.watch and verdict.reason == "신호 없음":
            verdict.tier, verdict.reason = WATCH, "관심 기업"
        return verdict

    def _rest(self, verdict: Verdict, article: Article, signals, items) -> None:
        if article.from_signal_query and (signals or items):'''))
