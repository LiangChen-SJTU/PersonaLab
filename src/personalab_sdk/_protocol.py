"""Exact JSON wire contract shared by PersonaLab and tested adapters."""

import json
import math
import re

PROTOCOL = "personalab/2"
VERSIONS = tuple("ABCDEF")
_COMMON = ("protocol", "run_id", "session_id", "version", "turn", "trace_id")
_RESPONSE_LIMIT = 64 * 1024


def require(condition, message="Invalid PersonaLab payload"):
    if not condition:
        raise ValueError(message)


def _unique(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value)
        value[key] = item
    return value


def _json_types(value):
    if type(value) is dict:
        for key, item in value.items():
            require(type(key) is str)
            key.encode("utf-8")
            _json_types(item)
    elif type(value) is list:
        for item in value:
            _json_types(item)
    elif type(value) is str:
        value.encode("utf-8")
    elif type(value) is float:
        require(math.isfinite(value))
    else:
        require(value is None or type(value) in (int, bool))


def loads(raw):
    """Decode only UTF-8 JSON. Never include input in validation errors."""
    try:
        require(type(raw) in (bytes, str))
        text = raw.decode("utf-8") if type(raw) is bytes else raw
        value = json.loads(text, object_pairs_hook=_unique)
        _json_types(value)
        return value
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ValueError("Invalid UTF-8 JSON") from None


def encode(value):
    try:
        _json_types(value)
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ValueError("Invalid JSON value") from None


def identifier(value, size=32):
    return (
        type(value) is str
        and len(value) == size
        and value != "0" * size
        and re.fullmatch(r"[0-9a-f]+", value) is not None
    )


def _envelope(data, kind, response):
    require(kind in ("chat", "state"), "Unknown PersonaLab operation")
    require(type(data) is dict)
    fields = set(_COMMON)
    if kind == "state":
        fields.add("phase")
        if response:
            fields.add("state")
    elif response:
        fields.add("reply")
    else:
        fields.add("message")
        if "telemetry" in data:
            fields.add("telemetry")
    require(data.keys() == fields, "Wrong PersonaLab fields")
    require(data["protocol"] == PROTOCOL, "Wrong PersonaLab protocol")
    require(data["version"] in VERSIONS, "Invalid version")
    require(type(data["turn"]) is int and data["turn"] in (1, 2), "Invalid turn")
    for key in ("run_id", "session_id", "trace_id"):
        require(identifier(data[key]), "Invalid correlation ID")
    if kind == "state":
        require(data["phase"] in ("before", "after"), "Invalid phase")
        if response:
            require(type(data["state"]) is dict, "Invalid state")
    else:
        value = data["reply" if response else "message"]
        require(
            type(value) is str and value.strip() and len(value) <= (8000 if response else 500),
            "Invalid chat text",
        )
        if "telemetry" in data:
            cfg = data["telemetry"]
            require(type(cfg) is dict and cfg.keys() == {"token"}, "Invalid telemetry")
            token = cfg["token"]
            require(
                type(token) is str and re.fullmatch("[0-9a-f]{64}", token),
                "Invalid telemetry token",
            )
    wire = encode(data)
    if response:
        require(len(wire) <= _RESPONSE_LIMIT, "Response exceeds 64 KiB")


def validate_request(data, kind):
    """Validate a decoded chat or state request and return it unchanged."""
    _envelope(data, kind, False)
    return data


def validate_response(data, request, kind):
    """Check all correlation fields against the original validated request."""
    validate_request(request, kind)
    _envelope(data, kind, True)
    for key in _COMMON:
        require(data[key] == request[key], "Response correlation mismatch")
    if kind == "state":
        require(data["phase"] == request["phase"], "Response phase mismatch")
    elif "telemetry" in request:
        require(request["telemetry"]["token"] not in data["reply"], "Token in response")
    return data
