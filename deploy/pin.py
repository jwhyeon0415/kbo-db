"""배포할 커밋과 public_api 파일의 해시를 deploy/vercel/pinned.json에 적는다. 푸시한 뒤에 실행한다.

python deploy/pin.py
"""

import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


commit = git("rev-parse", "origin/main").decode().strip()
names = git("ls-tree", "--name-only", f"{commit}:public_api").decode().split()
files = {
    n: hashlib.sha256(git("show", f"{commit}:public_api/{n}")).hexdigest() for n in names if n != "requirements.txt"
}
out = ROOT / "deploy" / "vercel" / "pinned.json"
out.write_text(json.dumps({"commit": commit, "files": files}, indent=2) + "\n")
print(out.read_text())
