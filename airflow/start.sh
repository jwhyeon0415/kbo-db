#!/bin/bash
# 시나리오 DB와 가상 업체 서버를 준비하고 Airflow를 한 프로세스 묶음(standalone)으로 켠다.
set -e
/app/venv/bin/python -m kbo_db.daily prepare --mode demo
/app/venv/bin/python -m kbo_db.daily vendor --mode demo --speed 0 &
exec airflow standalone
