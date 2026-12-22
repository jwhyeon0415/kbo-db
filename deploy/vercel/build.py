"""공개 저장소의 고정된 커밋에서 public_api 파일을 받아 해시를 확인한다."""

import hashlib
import json
import urllib.request

with open("pinned.json") as f:
    pinned = json.load(f)

for name, sha256 in pinned["files"].items():
    url = f"https://raw.githubusercontent.com/jwhyeon0415/kbo-db/{pinned['commit']}/public_api/{name}"
    body = urllib.request.urlopen(url, timeout=30).read()
    if hashlib.sha256(body).hexdigest() != sha256:
        raise SystemExit(f"해시가 다름: {name}")
    with open(name, "wb") as f:
        f.write(body)
    print(name, len(body))
