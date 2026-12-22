"""경기 준비 화면의 가상 데이터를 만든다.

python -m kbo_db.matchup            # 투구 생성 → 적재·검사 → 요청 SQL → reports/matchup.*
python -m kbo_db.matchup baseline   # 리그 평균(reference/league_2026.json)을 기본 DB에서 다시 구하기
"""

import sys

from kbo_db.matchup import build, league

if sys.argv[1:] == ["baseline"]:
    league.write()
elif sys.argv[1:]:
    raise SystemExit(__doc__)
else:
    result = build.build()
    build.write(result)
    print(f"투구 {result['loaded']:,}행 적재, 걸린 품질 규칙 {result['rules_failed']}개")
