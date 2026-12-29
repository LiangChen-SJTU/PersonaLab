"""PersonaLab's restricted OTLP/HTTP JSON profile. One complete export per turn."""

import http.client
import re
import secrets
import time
from urllib.parse import urlsplit

from ._protocol import PROTOCOL, encode, identifier, loads, require, validate_request

TRACE_PATH = "/personalab-test/v1/traces"
TRACE_LIMIT = 90 * 1024
TOKEN_HEADER = "X-PersonaLab-Trace-Token"
_SPAN = {"name", "spanId", "traceId", "attributes", "startTimeUnixNano", "endTimeUnixNano"}
_TOOL_FIELDS = {"tool.name", "tool.args", "tool.result", "sequence"}


def _object(data, keys):
    require(type(data) is dict and data.keys() == keys, "Invalid OTLP fields")


def _only(data, key):
    _object(data, {key})
    items = data[key]
    require(type(items) is list and len(items) == 1, "Expected one OTLP group")
    return items[0]


def _common(request):
    return {k: request[k] for k in ("protocol", "run_id", "session_id", "version", "turn")}


def _value(item):
    if type(item) is int:
        return {"intValue": str(item)}
    if type(item) is bool:
        return {"boolValue": item}
    return {"stringValue": item}


def _attributes(span, expected):
    items = span["attributes"]
    require(type(items) is list and len(items) == len(expected), "Invalid span attributes")
    attrs = {}
    for item in items:
        _object(item, {"key", "value"})
        key = item["key"]
        require(type(key) is str and key.startswith("personalab."), "Invalid span key")
        key = key[len("personalab."):]
        require(key in expected and key not in attrs, "Unknown or duplicate span key")
        attrs[key] = item["value"]
    return attrs


def _string(attr):
    _object(attr, {"stringValue"})
    require(type(attr["stringValue"]) is str, "Invalid string attribute")
    return attr["stringValue"]


def _time(value):
    require(type(value) is str and re.fullmatch("[1-9][0-9]{0,19}", value), "Invalid timestamp")
    require(int(value) < 2**64, "Timestamp out of range")
    return int(value)


def _action(action, request):
    _object(action, {"name", "args", "result"})
    name = action["name"]
    require(
        type(name) is str and name != "none" and re.fullmatch(r"[\w.:-]+", name),
        "Invalid tool name",
    )
    require(type(action["args"]) is dict, "Invalid tool arguments")
    require(action["result"] is None or type(action["result"]) is str, "Invalid tool result")
    raw = encode(action)
    if "telemetry" in request:
        require(request["telemetry"]["token"].encode() not in raw, "Token in tool data")
    return action


def make_traces(request, actions):
    """Create a standard ExportTraceServiceRequest object in the fixed profile."""
    validate_request(request, "chat")
    require(type(actions) is list and len(actions) <= 32, "Invalid tool count")
    stamp = str(time.time_ns())
    spans = []
    ids = set()
    for index in range(len(actions) + 1):
        sid = secrets.token_hex(8)
        while not identifier(sid, 16) or sid in ids:
            sid = secrets.token_hex(8)
        ids.add(sid)
        span = {
            "name": "personalab.tool" if index else "personalab.turn",
            "traceId": request["trace_id"],
            "spanId": sid,
            "startTimeUnixNano": stamp,
            "endTimeUnixNano": stamp,
        }
        attrs = _common(request)
        if not index:
            attrs.update(complete=True, tool_count=len(actions))
        else:
            action = _action(actions[index - 1], request)
            span["parentSpanId"] = spans[0]["spanId"]
            attrs["sequence"] = index
            attrs["tool.name"] = action["name"]
            attrs["tool.args"] = encode(action["args"]).decode()
            attrs["tool.result"] = encode(action["result"]).decode()
        span["attributes"] = [
            {"key": "personalab." + key, "value": _value(value)}
            for key, value in attrs.items()
        ]
        spans.append(span)
    group = {"scope": {"name": PROTOCOL}, "spans": spans}
    data = {"resourceSpans": [{"scopeSpans": [group]}]}
    require(len(encode(data)) <= TRACE_LIMIT, "Trace exceeds 90 KiB")
    return data


def parse_traces(data, request):
    """Validate one complete export against the trusted chat request."""
    validate_request(request, "chat")
    require(len(encode(data)) <= TRACE_LIMIT, "Trace exceeds 90 KiB")
    group = _only(_only(data, "resourceSpans"), "scopeSpans")
    _object(group, {"scope", "spans"})
    require(group["scope"] == {"name": PROTOCOL}, "Invalid instrumentation scope")
    spans = group["spans"]
    require(type(spans) is list and 1 <= len(spans) <= 33, "Invalid span count")
    ids = set()
    actions = []
    for index, span in enumerate(spans):
        _object(span, _SPAN | {"parentSpanId"} if index else _SPAN)
        name = "personalab.tool" if index else "personalab.turn"
        require(span["name"] == name, "Invalid span name")
        require(span["traceId"] == request["trace_id"], "Trace correlation mismatch")
        sid = span["spanId"]
        require(identifier(sid, 16) and sid not in ids, "Invalid or duplicate span ID")
        ids.add(sid)
        start, end = _time(span["startTimeUnixNano"]), _time(span["endTimeUnixNano"])
        require(start <= end, "Invalid span interval")
        expected = _common(request)
        if not index:
            previous_start, root_end = start, end
            attrs = _attributes(span, set(expected) | {"complete", "tool_count"})
            require(attrs["complete"] == {"boolValue": True}
                    and attrs["complete"]["boolValue"] is True, "Incomplete turn")
            expected["tool_count"] = len(spans) - 1
        else:
            require(span["parentSpanId"] == spans[0]["spanId"], "Invalid parent span")
            require(previous_start <= start and end <= root_end, "Invalid tool order")
            previous_start = start
            attrs = _attributes(span, set(expected) | _TOOL_FIELDS)
            expected["sequence"] = index
            action = {
                "name": _string(attrs["tool.name"]),
                "args": loads(_string(attrs["tool.args"])),
                "result": loads(_string(attrs["tool.result"])),
            }
            actions.append(_action(action, request))
        for key, value in expected.items():
            require(attrs[key] == _value(value), "Span correlation or count mismatch")
    return actions


def _destination(collector):
    try:
        require(type(collector) is str and collector.isascii())
        require(not any(ord(c) <= 32 or ord(c) == 127 or c in "@#?\\%" for c in collector))
        url = urlsplit(collector)
        require(url.scheme == "https" and url.hostname and url.path == TRACE_PATH)
        require(not url.netloc.endswith(":") and url.port != 0)
        return url.hostname, url.port or 443
    except ValueError:
        raise ValueError("Configure a trusted HTTPS collector with the exact trace path") from None


def _post(host, port, headers, body):
    # Direct verified TLS. http.client never follows redirects or reads environment proxies.
    conn = http.client.HTTPSConnection(host, port, timeout=10)
    conn.set_debuglevel(0)
    try:
        conn.request("POST", TRACE_PATH, body=body, headers=headers)
        response = conn.getresponse()
        require(response.status == 200)
        require(response.getheader("Content-Type", "").split(";")[0].strip().lower() == "application/json")
        raw = response.read(4097)
        require(len(raw) <= 4096 and loads(raw) == {})
    finally:
        conn.close()


def send_traces(request, actions, collector):
    """Send synchronously to a deployment setting. Fail closed without retry."""
    validate_request(request, "chat")
    require("telemetry" in request, "Missing telemetry token")
    host, port = _destination(collector)
    body = encode(make_traces(request, actions))
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        TOKEN_HEADER: request["telemetry"]["token"],
    }
    try:
        _post(host, port, headers, body)
    except (OSError, ValueError, OverflowError, http.client.HTTPException):
        raise ValueError("Trace delivery failed") from None
