"""매일 실행을 Airflow DAG로 옮긴 것. 단계와 순서는 자동 실행기와 같은 정의(steps.json)에서 읽는다.

지난 14일을 catchup으로 하루씩 차례로 처리한다. 재시도 간격 1시간은 가상 시계가 넘기므로 실제로는 1초만 기다린다.
"""

import json
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

STEP = "/app/venv/bin/python -m kbo_db.daily step {name} {{{{ ds }}}} --attempt {{{{ ti.try_number }}}}"

with DAG(
    "kbo_daily",
    schedule="@daily",
    start_date=pendulum.datetime(2026, 9, 14),
    end_date=pendulum.datetime(2026, 9, 27),
    catchup=True,
    max_active_runs=1,  # 정정 확인이 앞 날짜를 고치므로 날짜끼리는 겹치지 않게 한다
    default_args={"retries": 15, "retry_delay": timedelta(seconds=1)},
) as dag:
    needs = json.loads(Path("/app/steps.json").read_text())
    tasks = {}
    for name, before in needs.items():
        tasks[name] = BashOperator(task_id=name, bash_command=STEP.format(name=name))
        for b in before:
            tasks[b] >> tasks[name]
    # 업체 B 단계는 우리 팀 경기가 없는 날 건너뛴다. 건너뛰어도 정정 확인은 한다
    recheck = BashOperator(
        task_id="recheck", bash_command=STEP.format(name="recheck"), trigger_rule="none_failed_min_one_success"
    )
    [tasks[n] for n in needs if not any(n in b for b in needs.values())] >> recheck
