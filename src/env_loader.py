"""Tiện ích nạp tệp .env cục bộ nhẹ, không phụ thuộc thư viện ngoài và không in secret."""

from __future__ import annotations

import os
from pathlib import Path


def load_env_file(env_path: str | Path = ".env", *, override: bool = False) -> dict[str, str]:
    """Đọc các cặp KEY=VALUE từ tệp .env vào os.environ (không ghi đè mặc định)."""
    path = Path(env_path)
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if not key:
            continue
        loaded[key] = value
        if override or not os.environ.get(key):
            os.environ[key] = value
    return loaded
