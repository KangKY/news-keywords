# 기술주 공급 신호 뉴스 알림

구글 뉴스에서 "쇼티지·감산·품절" 같은 신호어와 "HBM·CCL·펠리클" 같은 품목어가 함께 나온 국내외 기사를 찾아 텔레그램으로 보냅니다. 30분마다 GitHub에서 무료로 돌아갑니다.

- **즉시 알림:** 제목에 신호어와 품목어가 함께 있는 기사. 하루 최대 20건
- **아침 묶음 알림:** 오전 8시 이후 첫 실행 때, 나머지 기사와 전날 알린 사건의 누적 기사 수
  - 🏢 관심 기업 · 📌 신호어+품목어 · 🛍 소비재 · 🔎 참고 칸으로 나눕니다
  - 🛍 소비재: 뷰티·미용의료·식품에서 "품절 대란·입점·수출 급증·FDA 허가" 같은 말이 나온 기사(뜨는 제품 찾기용)
  - "반등·업황 회복·턴어라운드"는 묶음 알림에만 실립니다

## 처음 설정

1. **봇 만들기:** 텔레그램에서 `@BotFather`에게 `/newbot`을 보내고 안내를 따르면 토큰을 줍니다. 토큰은 비밀번호와 같으니 파일이나 채팅에 남기지 마세요.
2. **채팅방 ID 확인:** 만든 봇에게 아무 말이나 보낸 뒤 PowerShell에서 실행합니다.

   ```powershell
   pip install -r requirements.txt
   $env:TELEGRAM_BOT_TOKEN = Read-Host "토큰"
   python -m newsalert chat-id
   ```

3. **GitHub에 비밀값 등록:** 저장소의 Settings → Secrets and variables → Actions → New repository secret에서 `TELEGRAM_BOT_TOKEN`과 `TELEGRAM_CHAT_ID`를 등록합니다.
4. **연결 확인:** 저장소의 Actions → 뉴스 알림 → Run workflow에서 `test`를 고릅니다. 텔레그램에 시험 메시지가 오면 끝입니다. 이후 30분마다 자동으로 돌아갑니다.

## 키워드와 알림 수 조정

[config/keywords.yaml](config/keywords.yaml)만 고치면 됩니다. GitHub 웹에서 바로 수정해도 됩니다.

| 하고 싶은 것 | 고칠 곳 |
|---|---|
| 알림이 너무 많다 | 해당 신호어·품목군의 `instant`를 `false`로 |
| 알림이 너무 적다 | `급증`, `2차전지` 등의 `instant`를 `true`로 |
| 특정 문구 때문에 엉뚱한 기사가 온다 | `filters`의 `ignore_phrases`(문구만 무시) 또는 `exclude`(기사째 버림) |
| 특정 매체를 빼고 싶다 | `filters`의 `block_sources` |
| 특정 기업 기사를 모두 받고 싶다 | `watch`에 기업 이름 추가 (아침 묶음 알림의 "관심 기업" 칸) |
| 소비재 품목·제품을 늘리고 싶다 | `뷰티`·`미용·의료기기`·`식품` 품목군의 `items` (검색에는 품목마다 앞의 두 단어만 씀) |

설정을 잘못 고치면 텔레그램으로 어디가 틀렸는지 한 번 알려 줍니다. 관련 종목은 참고용 예시이므로 직접 확인하고 고쳐 쓰세요.

## 새로 뜨는 소비재 후보 (월요일 아침)

월요일 08:30쯤, 최근 7일 소비재 기사 제목에서 브랜드·제품 이름을 뽑고 네이버 검색이 실제로 느는 것만 차트와 함께 보냅니다.

- 🆕 두 달 전까지 거의 검색되지 않던 이름, 🔥 4주 평균보다 30% 이상 늘었거나 3주 연속 느는 이름
- 엉뚱한 이름이나 이미 아는 제품이 오면 [config/trends.yaml](config/trends.yaml)의 `ignore`에 추가하세요. 규모 기준과 보고 수도 여기서 바꿉니다.
- 이름은 제목 맨 앞("이름, …")이나 따옴표 안에서만 뽑습니다. "정체는?"처럼 이름을 숨긴 제목은 잡지 못합니다.
- 설정: 네이버 API HUB(검색어 트렌드)에서 받은 키를 GitHub 비밀값 `NAVER_API_KEY_ID`, `NAVER_API_KEY`로 등록합니다. 로컬에서는 `.env`에 넣으면 됩니다(저장소에 올라가지 않음).
- 지금 받아 보기: Actions → 새로 뜨는 소비재 후보 → Run workflow. 로컬 미리 보기: `bash scripts/state.sh pull` 후 `python -m newsalert trends --dry-run`

## 알아둘 점

- 이 저장소는 공개입니다. 키워드와 `state` 브랜치(최근 7일 기사 기록)는 누구나 볼 수 있고, 토큰과 채팅방 ID는 보이지 않습니다.
- GitHub 예약 실행은 몇 분에서 십여 분 늦어질 수 있고, 붐비면 한 번씩 건너뛰기도 합니다.
- 공개 저장소에 60일 동안 활동이 없으면 GitHub이 예약 실행을 끌 수 있습니다. 메일이 오면 Actions 화면에서 다시 켜 주세요.

- 텔레그램에는 보냈는데 그 직후 GitHub 저장이 다섯 번 다 실패하면 같은 알림이 한 번 더 올 수 있습니다. 놓치는 것보다 낫다고 보고 이렇게 뒀습니다.

## 개발

```powershell
pip install -r requirements-dev.txt
python -m pytest
python -m newsalert run --dry-run   # 보내지 않고 화면에만 출력
```

판정은 `newsalert/judge.py`의 `Judge`만 바꾸면 LLM 방식으로 교체할 수 있습니다.
