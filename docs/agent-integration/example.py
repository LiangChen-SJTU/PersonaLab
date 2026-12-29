"""Local test adapter. No model, network listener or production database."""

from personalab_sdk import ToolRecorder, send_traces, validate_request, validate_response

# Replace at deployment from trusted server configuration. Never take a callback URL from chat.
COLLECTOR = "https://collector.invalid/personalab-test/v1/traces"
_drafts = {}


def _key(request):
    return request["run_id"], request["version"], request["session_id"]


def chat(request):
    validate_request(request, "chat")
    recorder = ToolRecorder()

    @recorder.tool("save_draft", fields=("ratio",), result=lambda row: row["status"])
    def save_draft(ratio):
        row = {"ratio": ratio, "status": "pending"}
        _drafts[_key(request)] = row
        return row

    reply = "请确认画幅。"
    if request["turn"] == 2:
        save_draft("3:4")
        reply = "已存为待确认草案。"

    response = {k: v for k, v in request.items() if k not in ("message", "telemetry")}
    response["reply"] = reply
    validate_response(response, request, "chat")
    if "telemetry" in request:
        # The CLI intercepts this transport in memory, even when actions == [].
        send_traces(request, recorder.actions, COLLECTOR)
    return response


def state(request):
    validate_request(request, "state")
    # Replace the fixture with an independent read-only data source in production.
    row = _drafts.get(_key(request))
    snapshot = {"count": int(row is not None), "draft": dict(row) if row else None}
    return validate_response(dict(request, state=snapshot), request, "state")
