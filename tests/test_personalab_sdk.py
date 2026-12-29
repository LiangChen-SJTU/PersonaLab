"""Offline contract checks. Works in the product tree and extracted SDK archive."""

import asyncio
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import importlib
from io import StringIO
from pathlib import Path
import secrets
import unittest
from unittest.mock import patch

import personalab_sdk as sdk
from personalab_sdk.__main__ import _check, main

HERE = Path(__file__).resolve().parent.parent
IN_TREE = (HERE / "docs" / "agent-integration" / "example.py").is_file()
DOCS = HERE / "docs" / "agent-integration" if IN_TREE else HERE
ADAPTER = "docs.agent-integration.example" if IN_TREE else "example"
COLLECTOR = "https://collector.invalid" + sdk.TRACE_PATH


def _spans(payload):
    return payload["resourceSpans"][0]["scopeSpans"][0]["spans"]


def _attribute(span, key):
    return next(item for item in span["attributes"] if item["key"] == "personalab." + key)


class Contract(unittest.TestCase):
    def setUp(self):
        self.token = secrets.token_hex(32)
        self.common = dict(protocol="personalab/2", run_id="1" * 32, session_id="2" * 32,
                           trace_id="3" * 32, turn=2, version="B")
        self.req = dict(self.common, message="测试", telemetry=dict(token=self.token))
        self.reply = dict(self.common, reply="收到")
        self.actions = [
            dict(name="save_draft", args={"ratio": "3:4", "details": [True, None]}, result="pending"),
            dict(name="save_draft", args={}, result=None),
        ]

    def reject(self, fn, *args):
        with self.assertRaises(ValueError) as caught:
            fn(*args)
        self.assertNotIn(self.token, str(caught.exception))

    def test_strict_json(self):
        self.assertEqual(sdk.loads('{"a":[1,2.5,null,true]}'.encode()), {"a": [1, 2.5, None, True]})
        for data in (None, {}, b"\xff", b"\xef\xbb\xbf{}", "NaN", "Infinity", "-Infinity", "1e999",
                     r'{"x":{"a":1,"\u0061":2}}', r'"\ud800"', '{"x": "' + self.token):
            self.reject(sdk.loads, data)

    def test_chat_roundtrip(self):
        for version, turn in (("A", 1), ("B", 2)):
            base = dict(self.common, version=version, turn=turn)
            req = dict(base, message="测" * 500)
            self.assertIs(sdk.validate_request(req, "chat"), req)
            reply = dict(base, reply="测" * 8000)
            self.assertIs(sdk.validate_response(reply, req, "chat"), reply)
        self.assertIs(sdk.validate_request(self.req, "chat"), self.req)
        self.assertIs(sdk.validate_response(self.reply, self.req, "chat"), self.reply)

    def test_version_correlation(self):
        self.assertEqual(sdk.VERSIONS, tuple("ABCDEF"))
        for version in sdk.VERSIONS:
            with self.subTest(version=version):
                other = "A" if version == "F" else "F"
                req = dict(self.req, version=version)
                reply = dict(self.reply, version=version)
                sdk.validate_response(reply, req, "chat")
                self.reject(sdk.validate_response, dict(reply, version=other), req, "chat")
                state = dict(self.common, version=version, phase="after")
                sdk.validate_response(dict(state, state={}), state, "state")
                self.reject(sdk.validate_response, dict(state, version=other, state={}), state, "state")
                traces = sdk.make_traces(req, self.actions)
                self.assertEqual(sdk.parse_traces(traces, req), self.actions)
                for span in _spans(traces):
                    value = _attribute(span, "version")["value"]
                    self.assertEqual(value, {"stringValue": version})
                    value["stringValue"] = other
                    self.reject(sdk.parse_traces, traces, req)
                    value["stringValue"] = version

    def test_bad_envelopes(self):
        self.reject(sdk.validate_request, self.req, "other")
        for key in self.req:
            if key != "telemetry":
                data = dict(self.req)
                del data[key]
                self.reject(sdk.validate_request, data, "chat")
        for key, values in {
            "protocol": ["personalab/1", None],
            "version": ["", "a", "f", "G", "AA", "AB", "ABCDEF", "A ", 1, True, None, []],
            "turn": [True, 1.0, "1", 0, 3],
            "message": ["", "\n ", 3, "x" * 501, "\ud800"],
            "action": [[]],
            "telemetry": [None, [], {}, {"token": self.token, "url": COLLECTOR},
                          {"token": "a" * 63}, {"token": "A" * 64}, {"token": 123}],
        }.items():
            for value in values:
                self.reject(sdk.validate_request, dict(self.req, **{key: value}), "chat")
        for key in ("trace_id", "run_id", "session_id"):
            for bad in ("0" * 32, "A" * 32, "Z" * 32, "0" * 31, "1" * 33, None):
                self.reject(sdk.validate_request, dict(self.req, **{key: bad}), "chat")

    def test_bad_responses(self):
        changes = {"run_id": "4" * 32, "session_id": "5" * 32, "trace_id": "6" * 32,
                   "protocol": "other", "version": "A", "turn": 1, "actions": [], "state": {},
                   "message": "test", "telemetry": self.req["telemetry"]}
        for key, value in changes.items():
            self.reject(sdk.validate_response, dict(self.reply, **{key: value}), self.req, "chat")
        for text in (None, "", " ", "x" * 8001, "bad " + self.token):
            self.reject(sdk.validate_response, dict(self.reply, reply=text), self.req, "chat")
        self.reject(sdk.validate_response, self.reply, dict(self.req, extra=True), "chat")

    def test_read_only_snapshot_contract(self):
        for phase in ("before", "after"):
            req = dict(self.common, phase=phase)
            answer = dict(req, state={"payload": [1, "two", None]})
            self.assertIs(sdk.validate_request(req, "state"), req)
            self.assertIs(sdk.validate_response(answer, req, "state"), answer)
            self.reject(sdk.validate_request, dict(req, telemetry=self.req["telemetry"]), "state")
            self.reject(sdk.validate_response, dict(answer, phase="before" if phase == "after"
                                                     else "after"), req, "state")
            for bad in (None, [], {"x": (1, 2)}, {3: 4}, {"x": float("inf")}, {"x": "测" * 22000}):
                self.reject(sdk.validate_response, dict(req, state=bad), req, "state")
        self.reject(sdk.validate_request, dict(self.common, phase="later"), "state")

    def test_complete_zero_and_repeated_calls(self):
        for actions in ([], self.actions, self.actions * 16):
            payload = sdk.make_traces(self.req, actions)
            self.assertEqual(sdk.parse_traces(payload, self.req), actions)
            self.assertEqual(len(_spans(payload)), 1 + len(actions))
            self.assertNotIn(self.token, repr(payload))
        self.reject(sdk.make_traces, self.req, self.actions * 17)
        for bad in (dict(name="none"), dict(name="tool with spaces"), dict(args=[]),
                    dict(result=1), dict(extra="x"), dict(result=self.token),
                    dict(args={"x": self.token}), dict(args={"x": "x" * 92160})):
            self.reject(sdk.make_traces, self.req, [dict(self.actions[0], **bad)])

    def test_trace_structure(self):
        invalid = [
            lambda p, s: p.update(extra=True),
            lambda p, s: p["resourceSpans"].append({}),
            lambda p, s: p["resourceSpans"][0]["scopeSpans"].append({}),
            lambda p, s: s.clear(),
            lambda p, s: s.pop(),
            lambda p, s: s.reverse(),
            lambda p, s: s.append(s[1]),
            lambda p, s: s[1].update(spanId=s[2]["spanId"]),
            lambda p, s: s[0].update(spanId="0" * 16),
            lambda p, s: s[0].update(parentSpanId=s[1]["spanId"]),
            lambda p, s: s[1].update(parentSpanId=s[2]["spanId"]),
            lambda p, s: s[1].update(traceId="f" * 32),
            lambda p, s: s[1].update(droppedAttributesCount=1),
            lambda p, s: s[0].update(endTimeUnixNano="18446744073709551616"),
            lambda p, s: s[1].update(startTimeUnixNano="1"),
            lambda p, s: s[1]["attributes"].append(s[1]["attributes"][0]),
            lambda p, s: s[1]["attributes"].__setitem__(1, s[1]["attributes"][0]),
            lambda p, s: s[1]["attributes"][0].update(key=[]),
            lambda p, s: s[0].update(attributes=None),
        ]
        data = sdk.make_traces(self.req, self.actions)
        for mutate in invalid:
            sample = deepcopy(data)
            mutate(sample, _spans(sample))
            self.reject(sdk.parse_traces, sample, self.req)

    def test_trace_attributes(self):
        for index, key, value in [
            (0, "complete", {"boolValue": 1}), (0, "complete", {"boolValue": False}),
            (0, "tool_count", {"intValue": "3"}), (0, "tool_count", {"intValue": 2}),
            (0, "version", {"stringValue": "A"}), (1, "run_id", {"stringValue": "4" * 32}),
            (2, "session_id", {"stringValue": "5" * 32}), (2, "turn", {"intValue": "1"}),
            (2, "protocol", {"stringValue": "other"}), (2, "sequence", {"intValue": "1"}),
            (1, "tool.args", {"stringValue": '{"x":1,"x":2}'}),
            (1, "tool.args", {"stringValue": "[]"}), (1, "tool.result", {"stringValue": "42"}),
            (1, "tool.name", {"stringValue": "none"}), (1, "tool.result", {}),
        ]:
            data = sdk.make_traces(self.req, self.actions)
            _attribute(_spans(data)[index], key)["value"] = value
            self.reject(sdk.parse_traces, data, self.req)

    def test_only_direct_trusted_transport(self):
        with patch("personalab_sdk._traces.http.client.HTTPSConnection") as connect:
            for url in (None, "http://collector.invalid" + sdk.TRACE_PATH, COLLECTOR + "?key",
                        COLLECTOR + "#", "https://user@example.invalid" + sdk.TRACE_PATH,
                        COLLECTOR + "\n", "https://collector.invalid/other"):
                self.reject(sdk.send_traces, self.req, [], url)
            self.reject(sdk.send_traces, dict(self.common, message="test"), [], COLLECTOR)
            connect.assert_not_called()
            conn = connect.return_value
            response = conn.getresponse.return_value
            response.getheader.return_value = "application/json; charset=utf-8"
            response.status = 200
            response.read.return_value = b"{}"
            sdk.send_traces(self.req, self.actions, COLLECTOR)
            connect.assert_called_once_with("collector.invalid", 443, timeout=10)
            self.assertEqual(conn.request.call_args.args, ("POST", sdk.TRACE_PATH))
            sent = conn.request.call_args.kwargs
            self.assertEqual(sent["headers"], {"Accept": "application/json",
                            "Content-Type": "application/json", "X-PersonaLab-Trace-Token": self.token})
            self.assertEqual(sdk.parse_traces(sdk.loads(sent["body"]), self.req), self.actions)
            for status, body in ((307, b"{}"), (409, b"{}"), (200, b'{"partialSuccess":{}}'),
                                 (200, b""), (200, b" " * 4096 + b"{}")):
                response.status = status
                response.read.return_value = body
                self.reject(sdk.send_traces, self.req, [], COLLECTOR)
            conn.request.side_effect = OSError(self.token)
            self.reject(sdk.send_traces, self.req, [], COLLECTOR)
            self.assertEqual(conn.request.call_count, 7)
            self.assertEqual(conn.close.call_count, 7)

    def test_hook_allowlist_errors_and_copy(self):
        recorder = sdk.ToolRecorder()

        @recorder.tool("draft", fields=("draft",), result=lambda row: row["status"])
        def save(draft, secret):
            draft["value"] = "changed"
            return {"status": "pending", "credential": secret}

        @recorder.tool("denied")
        def denied():
            raise PermissionError("denied")

        save({"value": "initial"}, self.token)
        with self.assertRaises(PermissionError):
            denied()
        expected = [{"name": "draft", "args": {"draft": {"value": "initial"}}, "result": "pending"},
                    {"name": "denied", "args": {}, "result": "error"}]
        self.assertEqual(recorder.actions, expected)
        recorder.actions[0]["args"].clear()
        self.assertEqual(recorder.actions, expected)
        self.assertNotIn(self.token, repr(recorder.actions))

    def test_async_invocation_order(self):
        recorder = sdk.ToolRecorder()

        @recorder.tool("echo", fields=("n",), result=str)
        async def echo(n):
            if n == 1:
                await asyncio.sleep(0)
            self.reject(lambda: recorder.actions)
            return n

        # Step coroutines explicitly so an offline check never needs a loopback socket.
        first, second = echo(1), echo(2)
        self.assertIsNone(first.send(None))
        with self.assertRaises(StopIteration):
            second.send(None)
        with self.assertRaises(StopIteration):
            first.send(None)
        self.assertEqual([a["result"] for a in recorder.actions], ["1", "2"])

    def test_documented_examples(self):
        spec = sdk.loads((DOCS / "personalab-v2.openapi.json").read_bytes())
        schemas = spec["components"]["schemas"]
        for name in ("ChatRequest", "ChatResponse", "StateRequest", "StateResponse"):
            self.assertEqual(schemas[name]["properties"]["version"]["enum"], list(sdk.VERSIONS))
        version_attr = next(item["properties"] for item in schemas["IdentityAttribute"]["oneOf"]
                            if item["properties"]["key"]["enum"] == ["personalab.version"])
        self.assertEqual(version_attr["value"]["properties"]["stringValue"]["enum"], list(sdk.VERSIONS))
        for kind in ("chat", "state"):
            op = spec["paths"]["/" + kind]["post"]
            request = op["requestBody"]["content"]["application/json"]["example"]
            response = op["responses"]["200"]["content"]["application/json"]["example"]
            self.assertEqual(request["version"], "F")
            sdk.validate_response(response, request, kind)
            if kind == "chat":
                fixture = sdk.loads((DOCS / "traces-v2.json").read_bytes())
                self.assertEqual(sdk.parse_traces(fixture, request), [
                    {"name": "save_draft", "args": {"ratio": "3:4"}, "result": "pending"}
                ])

    def test_cli_version_counts_and_isolation(self):
        adapter = importlib.import_module(ADAPTER)
        with patch("personalab_sdk._traces.http.client.HTTPSConnection") as connect:
            for count in range(1, 7):
                with self.subTest(count=count), patch.object(adapter, "chat", wraps=adapter.chat) as chat:
                    output = StringIO()
                    argv = ["personalab_sdk", "check", ADAPTER, "--traces", "--versions", str(count)]
                    with redirect_stdout(output), patch("sys.argv", argv):
                        self.assertEqual(main(), 0)
                    self.assertEqual(output.getvalue(),
                                     f"PASS  chat={2 * count}  state={4 * count}  traces={2 * count}\n")
                    requests = [call.args[0] for call in chat.call_args_list]
                    self.assertEqual([(r["version"], r["turn"]) for r in requests],
                                     [(v, t) for v in "ABCDEF"[:count] for t in (1, 2)])
                    self.assertEqual(len({r["run_id"] for r in requests}), 1)
                    self.assertEqual(len({r["session_id"] for r in requests}), count)
                    for first, second in zip(requests[::2], requests[1::2]):
                        self.assertEqual(first["session_id"], second["session_id"])
                    self.assertEqual(len({r["trace_id"] for r in requests}), 2 * count)
                    self.assertEqual(len({r["telemetry"]["token"] for r in requests}), 2 * count)
            connect.assert_not_called()

    def test_cli_defaults_and_options(self):
        for args, expected in [
            ([], "PASS  chat=4  state=8  traces=4"),
            (["check", ADAPTER, "--traces"], "PASS  chat=4  state=8  traces=4"),
            (["--versions", "1"], "PASS  chat=2  state=4  traces=2"),
            (["--versions", "6"], "PASS  chat=12  state=24  traces=12"),
            (["--versions", "3", "check", ADAPTER, "--chat-only"], "PASS  chat=6  state=0  traces=0"),
        ]:
            output = StringIO()
            with self.subTest(args=args), redirect_stdout(output), patch("sys.argv", ["personalab_sdk", *args]):
                self.assertEqual(main(), 0)
                self.assertEqual(output.getvalue(), expected + "\n")

    def test_cli_rejects_invalid_versions(self):
        for args in ([], ["check", ADAPTER]):
            for count in ("0", "-1", "7", "1.5", "A"):
                argv = ["personalab_sdk", *args, "--versions", count]
                with self.subTest(argv=argv), redirect_stderr(StringIO()), patch("sys.argv", argv):
                    with self.assertRaises(SystemExit) as caught:
                        main()
                    self.assertEqual(caught.exception.code, 2)
        with redirect_stdout(StringIO()):
            for count in (0, -1, 7, 1.0, True, None):
                self.assertEqual(_check(ADAPTER, True, True, count), 1)

    def test_cli_with_local_adapter(self):
        output = StringIO()
        with patch("personalab_sdk._traces.http.client.HTTPSConnection") as connect:
            with redirect_stdout(output):
                self.assertEqual(_check(None, True, True), 0)
                self.assertEqual(_check(ADAPTER, True, True), 0)
                self.assertEqual(_check(ADAPTER, False, False), 0)
                with patch.object(importlib.import_module(ADAPTER), "send_traces", return_value=None):
                    self.assertEqual(_check(ADAPTER, True, True), 1)
            connect.assert_not_called()
        self.assertIn("PASS  chat=4  state=8  traces=4", output.getvalue())
        self.assertIn("FAIL", output.getvalue())


if __name__ == "__main__":
    unittest.main()
