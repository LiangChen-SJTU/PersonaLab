"""Local contract probe. Run with python -m personalab_sdk [check adapter --traces] [--versions N]."""

import argparse
import importlib
import secrets
from unittest.mock import patch

from . import PROTOCOL, VERSIONS, loads, parse_traces, send_traces, validate_request, validate_response
from ._protocol import encode, require
from ._traces import TOKEN_HEADER, TRACE_PATH


class _SelfTest:
    @staticmethod
    def chat(request):
        reply = dict(request)
        reply.pop("message")
        reply.pop("telemetry")
        actions = [] if request["turn"] == 1 else [
            {"name": "save_draft", "args": {"ratio": "3:4"}, "result": "pending"}
        ]
        send_traces(request, actions, "https://collector.invalid" + TRACE_PATH)
        return dict(reply, reply="OK")

    @staticmethod
    def state(request):
        return dict(request, state={})


def _check(module, traces, state, versions=2):
    stage = "版本数量"
    chats = 0
    try:
        require(type(versions) is int and 1 <= versions <= len(VERSIONS))
        stage = "导入本地适配器"
        service = importlib.import_module(module) if module else _SelfTest
        run_id = secrets.token_hex(16)
        for version in VERSIONS[:versions]:
            session_id = secrets.token_hex(16)
            for turn in (1, 2):
                envelope = dict(protocol=PROTOCOL, run_id=run_id, session_id=session_id,
                                version=version, turn=turn, trace_id=secrets.token_hex(16))
                prefix = f"版本 {version} 第 {turn} 轮"
                request = dict(envelope, message=("请仅创建一份测试草案。" if turn == 1
                                                   else "画幅 3:4，保留为草案。"))
                if traces:
                    request["telemetry"] = {"token": secrets.token_hex(32)}
                packages = []

                def capture(host, port, headers, body):
                    packages.append((headers, body))

                def probe(kind, data):
                    validate_request(data, kind)
                    answer = getattr(service, kind)(loads(encode(data)))
                    validate_response(answer, data, kind)

                with patch("personalab_sdk._traces._post", capture):
                    if state:
                        stage = f"{prefix} state before"
                        probe("state", dict(envelope, phase="before"))
                        require(not packages)
                    stage = f"{prefix} chat"
                    probe("chat", request)
                    stage = f"{prefix} traces"
                    require(len(packages) == int(traces))
                    if traces:
                        headers, body = packages[0]
                        require(headers[TOKEN_HEADER] == request["telemetry"]["token"])
                        parse_traces(loads(body), request)
                    if state:
                        stage = f"{prefix} state after"
                        probe("state", dict(envelope, phase="after"))
                        require(len(packages) == int(traces))
                chats += 1
    except Exception:
        print(f"FAIL  {stage}。请检查回调、关联字段和数据结构。")
        return 1
    print(f"PASS  chat={chats}  state={chats * 2 if state else 0}  traces={chats if traces else 0}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="PersonaLab v2 离线自检和本地适配器契约测试")
    check = parser.add_subparsers(dest="command").add_parser("check", help="调用受信任的本地测试适配器")
    for command in (parser, check):
        command.add_argument("--versions", type=int, choices=range(1, len(VERSIONS) + 1),
                             default=argparse.SUPPRESS, help="从 A 起依次测试的版本数，默认 2")
    parser.set_defaults(versions=2)
    check.add_argument("module", help="可导入的 Python 模块名，提供 chat(request) 和 state(request)")
    check.add_argument("--traces", action="store_true", help="验证每轮向 SDK 提交的工具清单")
    check.add_argument("--chat-only", action="store_true", help="跳过状态查询")
    args = parser.parse_args()
    if args.command == "check":
        return _check(args.module, args.traces, not args.chat_only, args.versions)
    return _check(None, True, True, args.versions)


if __name__ == "__main__":
    raise SystemExit(main())
