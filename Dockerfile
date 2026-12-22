# 매일 실행 시나리오용 이미지. 백업에 쓰는 pg_dump가 서버와 같은 17이어야 한다.
FROM python:3.13-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY sql ./sql
COPY contracts ./contracts
RUN pip install --no-cache-dir -e .
ENV KBO_DB_ROOT=/app PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "kbo_db.daily"]
