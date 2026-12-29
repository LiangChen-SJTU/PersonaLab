"""Run the local PersonaLab demo. Python 3.11+, standard library only."""

import argparse
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time
from urllib.parse import urlsplit

from persona import api, config, engine
from persona.portraits import validate

ASSETS = {
    "/": ("web/index.html", "text/html"),
    "/portrait.css": ("web/portrait.css", "text/css"),
    "/portrait.js": ("web/portrait.js", "text/javascript"),
    "/sample.json": ("examples/old_street.json", "application/json"),
}


class Studio:
    """A single local workspace. A failed request never replaces a conversation."""

    def __init__(self, default=None):
        self.default = default
        self.lock = threading.Lock()
        self.history = OrderedDict()

    def execute(self, path, payload, key):
        if "api" in payload or key is not None:
            client = api.parse(payload.get("api"), key)
        else:
            client = self.default
        if client is None:
            raise ValueError("请先填写 API 配置，或在本机配置模型后重启。")
        if path == "/api/test":
            if set(payload) - {"api"}:
                raise ValueError("连接测试仅接受 API 配置。")
            start = time.monotonic()
            api.probe(client, start + 85)
            return {
                "message": "连接成功，模型返回了有效的 JSON。",
                "ms": round(1000 * (time.monotonic() - start)),
            }
        if path != "/api/turn" or payload.get("consent") is not True:
            raise ValueError("请先确认本轮人物资料的使用范围。")
        text, people = validate(payload)
        prev = payload.get("prev", "")
        if not isinstance(prev, str) or len(prev) > 64:
            raise ValueError("请检查对话编号。")
        history = []
        if prev:
            prior = self.history.get(prev)
            if prior is None:
                raise ValueError("找不到上一轮记录，请开始新模拟。")
            if people != prior["people"]:
                raise ValueError("人物资料发生变化，请开始新模拟。")
            history = prior["turns"]
        turn = engine.simulate(client, people, history, text)
        receipt = secrets.token_hex(16)
        result = {"people": people, "turns": [*history, turn], "receipt": receipt}
        self.history[receipt] = result
        while len(self.history) > 32:
            self.history.popitem(last=False)
        return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Neither addresses and prompts nor HTTP headers belong in access logs.
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def reply(self, status, value, mime="application/json"):
        data = (
            value
            if isinstance(value, bytes)
            else json.dumps(value, ensure_ascii=False).encode("utf8")
        )
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'; object-src 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def local_request(self):
        authority = f"127.0.0.1:{self.server.server_port}"
        return (
            self.headers.get("Host") == authority
            and self.headers.get("Origin", "http://" + authority)
            == "http://" + authority
        )

    def do_GET(self):
        if not self.local_request():
            return self.reply(403, {"message": "请使用终端打印的本机地址。"})
        path = urlsplit(self.path).path
        if path == "/api/config":
            client = self.server.studio.default
            return self.reply(
                200,
                {
                    "configured": bool(client),
                    "model": client.model if client else "",
                    "host": client.host if client else "",
                },
            )
        if path not in ASSETS:
            return self.reply(404, {"message": "未找到资源。"})
        filename, mime = ASSETS[path]
        self.reply(200, (config.ROOT / filename).read_bytes(), mime)

    def do_POST(self):
        if (
            not self.local_request()
            or self.headers.get("X-PersonaLab") != "1"
            or self.headers.get_content_type() != "application/json"
            or self.headers.get("Transfer-Encoding") is not None
        ):
            return self.reply(403, {"message": "请从本机演示页发起请求。"})
        if self.path not in ("/api/test", "/api/turn"):
            return self.reply(404, {"message": "未找到接口。"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 100000:
                raise ValueError()
            payload = json.loads(self.rfile.read(size).decode("utf8"))
            if not isinstance(payload, dict):
                raise ValueError()
            json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf8")
        except (ValueError, RecursionError, OverflowError):
            return self.reply(400, {"message": "请求格式无效或资料过长。"})
        studio = self.server.studio
        if not studio.lock.acquire(blocking=False):
            return self.reply(409, {"message": "已有请求正在运行，请等待本轮结束。"})
        try:
            result = studio.execute(
                self.path, payload, self.headers.get("X-Portrait-Api-Key")
            )
        except api.Unavailable as exc:
            return self.reply(
                422, {"message": api.ERRORS.get(exc.args[0], api.ERRORS["api"])}
            )
        except (KeyError, TypeError, AttributeError):
            return self.reply(400, {"message": "请检查人物资料是否完整。"})
        except ValueError as exc:
            return self.reply(400, {"message": str(exc)})
        except Exception:
            return self.reply(500, {"message": "本轮模拟未完成，没有自动重试。"})
        finally:
            studio.lock.release()
        self.reply(200, result)


def server(port, client):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.studio = Studio(client)
    return httpd


def main():
    parser = argparse.ArgumentParser(description="PersonaLab • 三人独立对话模拟")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--check", action="store_true", help="离线核验已记录的输入与输出"
    )
    parser.add_argument("--ask", help="对三个示例人物发起一轮真实模型请求")
    args = parser.parse_args()
    if args.check:
        from evaluate import check

        check()
        return
    try:
        client = config.load()
    except (api.Unavailable, ValueError, OSError):
        parser.error(
            "模型配置无效。请检查 config.local.json 或 PERSONALAB_* 环境变量。"
        )
    if args.ask:
        if not client:
            parser.error("请先设置本机模型或 API 配置。")
        sample = json.loads(
            (config.ROOT / "examples/old_street.json").read_text("utf8")
        )
        try:
            text, people = validate({"text": args.ask, "people": sample["people"]})
            turn = engine.simulate(client, people, [], text)
        except api.Unavailable as exc:
            parser.error(api.ERRORS[exc.args[0]])
        except ValueError as exc:
            parser.error(str(exc))
        print(json.dumps(turn, indent=2, ensure_ascii=False))
        return
    if not 0 <= args.port <= 65535:
        parser.error("端口无效")
    with server(args.port, client) as httpd:
        print(f"PersonaLab  http://127.0.0.1:{httpd.server_port}/", flush=True)
        print("按 Ctrl+C 退出。")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
