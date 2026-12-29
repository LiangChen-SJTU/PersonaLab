"""Local configuration and public HTTPS overrides are deliberately separate."""

import json
import os
from pathlib import Path
import re

from . import api

ROOT = Path(__file__).resolve().parents[1]


def load():
    names = ("PERSONALAB_BASE_URL", "PERSONALAB_MODEL", "PERSONALAB_API_KEY")
    path = ROOT / "config.local.json"
    if any(name in os.environ for name in names):
        # Do not mix an environment key with a destination from a different file.
        base, model, key = (os.getenv(name, "") for name in names)
    elif path.is_file():
        values = json.loads(path.read_text("utf-8-sig"))
        if not isinstance(values, dict) or set(values) - {"base", "model", "api_key"}:
            raise ValueError("请检查 config.local.json 的字段。")
        base, model, key = (
            values.get(name, "") for name in ("base", "model", "api_key")
        )
    else:
        return None
    if not all(isinstance(v, str) for v in (base, model, key)):
        raise ValueError("配置必须是字符串。")
    local = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})(/[A-Za-z0-9_~./-]*)?", base)
    if not local:
        return api.parse({"base": base, "model": model}, key)
    port = int(local[1])
    path = (local[2] or "").rstrip("/")
    if (
        not 1 <= port <= 65535
        or not 1 <= len(model) <= 192
        or not model.isprintable()
        or model != model.strip()
        or ".." in path
        or "//" in path
        or (
            key
            and (key in model or not re.fullmatch(r"[a-zA-Z0-9._+/~=-]{8,512}", key))
        )
    ):
        raise ValueError("请检查本机模型配置。")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return api.Api("127.0.0.1", path, model, key, local_port=port)
