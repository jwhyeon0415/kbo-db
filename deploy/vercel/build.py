"""공개 저장소의 고정된 커밋에서 public_api 파일을 받아 해시를 확인한다."""

import hashlib
import urllib.request

COMMIT = "6f169d79855334038afa0b3f60e502d230ad07d2"
FILES = {
    "app.py": "77c4a34f8d65ff59b9c28071786e17698f173c4a6fad30155e2c8d937281e038",
    "index.html": "51bec38116ec9ae27d7231487bf949f980dcfb604bda17c7a7a6d581e02b29c1",
    "public.sqlite": "a0f64fd14995d203f011e60dab06a60d10964724b2ffc3537ce15569482b3a55",
}

for name, sha256 in FILES.items():
    url = f"https://raw.githubusercontent.com/jwhyeon0415/kbo-db/{COMMIT}/public_api/{name}"
    body = urllib.request.urlopen(url, timeout=30).read()
    if hashlib.sha256(body).hexdigest() != sha256:
        raise SystemExit(f"해시가 다름: {name}")
    with open(name, "wb") as f:
        f.write(body)
    print(name, len(body))
