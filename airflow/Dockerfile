# 로컬 비교용. Airflow와 프로젝트의 의존성이 섞이지 않게 가상환경을 나눈다.
FROM apache/airflow:slim-3.4.1-python3.13
USER root
RUN mkdir -p /app /scenario && chown airflow /app /scenario
USER airflow
WORKDIR /app
COPY --chown=airflow pyproject.toml README.md ./
COPY --chown=airflow src ./src
COPY --chown=airflow sql ./sql
COPY --chown=airflow contracts ./contracts
COPY --chown=airflow airflow/kbo_daily.py /opt/airflow/dags/
COPY --chown=airflow airflow/start.sh ./
RUN python -m venv /app/venv && /app/venv/bin/pip install --no-cache-dir -q -e . \
    && KBO_DB_ROOT=/app /app/venv/bin/python -m kbo_db.daily steps > /app/steps.json
ENV KBO_DB_ROOT=/app PYTHONUNBUFFERED=1
ENTRYPOINT ["bash", "/app/start.sh"]
