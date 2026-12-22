"""경로와 접속 정보. 값은 환경 변수로 바꿀 수 있다."""

import os
from pathlib import Path

ROOT = Path(os.environ.get("KBO_DB_ROOT", Path(__file__).resolve().parents[2]))
DATA_DIR = Path(os.environ.get("KBO_DATA_DIR", ROOT / "data"))
RAW_DIR = DATA_DIR / "raw"
STATCAST_DIR = DATA_DIR / "statcast"
SQL_DIR = ROOT / "sql"
REPORT_DIR = ROOT / "reports"

# docker-compose.yml의 로컬 개발용 기본값
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://kbo:kbo@localhost:55432/kbo")
