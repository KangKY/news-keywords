#!/usr/bin/env bash
# 실행 상태(state/state.json)를 state 브랜치에서 읽고 쓴다.
# 브랜치에는 항상 커밋 1개만 남겨 기록이 쌓이지 않게 한다.
set -euo pipefail

case "${1:-}" in
  pull)
    rc=0
    git ls-remote --exit-code --heads origin refs/heads/state >/dev/null || rc=$?
    if [ "$rc" -eq 2 ]; then
      echo "state 브랜치가 없어 새로 시작합니다"
    elif [ "$rc" -ne 0 ]; then
      # 접속 실패를 '상태 없음'으로 착각하면 이미 보낸 알림이 다시 나간다
      echo "state 브랜치를 확인하지 못했습니다" >&2
      exit 1
    else
      git fetch --quiet --depth=1 origin refs/heads/state
      mkdir -p state
      git show FETCH_HEAD:state.json > state/state.json
    fi
    ;;
  push)
    [ -f state/state.json ] || exit 0
    export GIT_AUTHOR_NAME="github-actions[bot]" GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"
    export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
    blob=$(git hash-object -w --no-filters state/state.json)
    tree=$(printf '100644 blob %s\tstate.json\n' "$blob" | git mktree)
    commit=$(git commit-tree "$tree" -m "실행 상태")
    for attempt in 1 2 3 4 5; do
      git push --quiet --force origin "$commit:refs/heads/state" && exit 0
      sleep $((attempt * 5))
    done
    echo "상태를 저장하지 못했습니다. 다음 실행에서 알림이 중복될 수 있습니다" >&2
    exit 1
    ;;
  *)
    echo "사용법: scripts/state.sh pull|push" >&2
    exit 2
    ;;
esac
