"""Download PresentMon (the console application) into tools/presentmon/ and verify it.

Only one exact release is fetched: the URL, size and SHA-256 below are pinned. Nothing else is downloaded and a
mismatch deletes the partial file and fails. PresentMon is MIT licensed: https://github.com/GameTechDev/PresentMon

    .venv\\Scripts\\python scripts\\get_presentmon.py
"""
from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
from pathlib import Path

URL = "https://github.com/GameTechDev/PresentMon/releases/download/v2.6.1/PresentMon-2.6.1-x64.exe"
SIZE = 980_320
SHA256 = "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a"
ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "tools" / "presentmon" / "PresentMon-2.6.1-x64.exe"


def verify(data: bytes) -> str | None:
    """None when `data` is exactly the pinned release, else the reason it is refused."""
    if len(data) != SIZE:
        return f"size {len(data)} bytes, expected {SIZE}"
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        return f"SHA-256 {digest}, expected {SHA256}"
    return None


def download(target: Path = TARGET, opener=urllib.request.urlopen) -> Path:
    """Fetch, verify and only then move into place. Raises RuntimeError when the file is refused."""
    if target.is_file() and verify(target.read_bytes()) is None:
        return target
    with opener(URL, timeout=60) as resp:
        data = resp.read(SIZE + 1)  # never read more than one byte over the pinned size
    problem = verify(data)
    if problem:
        raise RuntimeError("PresentMon download refused: " + problem)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return target


def main() -> int:
    try:
        path = download()
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"OK: {path} ({SIZE} bytes, SHA-256 verified)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
