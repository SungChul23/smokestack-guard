#!/usr/bin/env bash
# 카탈로그를 화면 저장소로 복사하고, 현황 문서·시험용 계획을 다시 만든다.
#   scripts/sync_catalog.sh <web-v2 저장소 경로>
# 카탈로그를 고친 뒤 version을 올리고 이 스크립트를 돌린다. 서버 시험(tests/test_catalog.py)이 먼저 통과해야 한다.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
web="${1:?web-v2 저장소 경로를 주십시오}"
cards="$web/src/agent/cards"
python -m pytest -q "$here/tests/test_catalog.py"
cp "$here/app/catalog/cards.json" "$cards/cards.json"
mkdir -p "$here/docs"
python "$here/scripts/gen_card_doc.py" "$here/docs/카드질문_현황.md" "$cards/card_plans.json"
cp "$cards/card_plans.json" "$here/tests/fixtures/card_plans.json"
echo "복사함: $(python -c "import json,sys;print(json.load(open(sys.argv[1]))['version'])" "$cards/cards.json")"
