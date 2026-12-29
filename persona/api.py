"""OpenAI-compatible Chat Completions. Loopback endpoints require local configuration."""

from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit


# No upstream messages or exceptions are returned to the browser.
ERRORS = {
    "address": "请填写公网 HTTPS 地址，网页只支持 443 端口，不要包含用户名、密钥、参数或锚点。",
    "public": "该地址不符合公网访问要求，请检查域名。",
    "model": "请检查模型名称。请填写服务商提供的模型 ID。",
    "key": "请检查 API 密钥及访问权限。",
    "network": "无法连接到该 API，请检查地址和服务可用性。",
    "tls": "无法验证 HTTPS 证书，请检查域名和证书。",
    "redirect": "接口返回了重定向。请直接填写最终的 HTTPS 地址。",
    "timeout": "API 响应超时，本次不会自动重试。",
    "funds": "请检查自有 API 的可用额度。",
    "rate": "API 请求受限，请稍后再试。",
    "format": "模型未返回完整的 JSON 回答，请检查模型是否支持该格式。",
    "request": "接口不接受当前请求，请检查 Chat Completions 地址和模型 ID。",
    "api": "自有 API 调用未完成，请检查服务商和模型。",
}
MAX_REPLY = 131072
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
SPECIAL = tuple(
    map(
        ipaddress.ip_network,
        (
            "192.0.0.0/24",
            "192.88.99.0/24",
            "64:ff9b:1::/48",
            "2001::/23",
            "3fff::/20",
        ),
    )
)


class Unavailable(Exception):
    pass


@dataclass(frozen=True, repr=False)
class Api:
    host: str
    path: str
    model: str
    key: str = field(repr=False)
    local_port: int | None = None


def public_ip(address):
    ip = ipaddress.ip_address(address)
    return (
        ip.is_global
        and not (
            ip.is_multicast
            or ip.is_reserved
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_unspecified
            or ip.is_private
            or str(ip) == "168.63.129.16"
        )
        and not any(ip in net for net in SPECIAL)
        and (
            ip.version == 4
            or (
                not ip.ipv4_mapped
                and not ip.sixtofour
                and not ip.teredo
                and ip in ipaddress.ip_network("2000::/3")
            )
        )
    )


def parse(payload, key):
    if not isinstance(payload, dict) or set(payload) != {"base", "model"}:
        raise Unavailable("address")
    base, model = payload["base"], payload["model"]
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.~+/=-]{8,512}", key):
        raise Unavailable("key")
    if (
        not isinstance(base, str)
        or not 9 <= len(base) <= 512
        or not base.isascii()
        or any(ord(ch) <= 32 or ord(ch) == 127 or ch in "@\\?#%" for ch in base)
        or key in base
    ):
        raise Unavailable("address")
    try:
        u = urlsplit(base)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        raise Unavailable("address") from None
    if (
        u.scheme != "https"
        or not host
        or len(host) > 253
        or port not in (None, 443)
        or u.netloc.endswith(":")
        or u.username is not None
        or u.password is not None
    ):
        raise Unavailable("address")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (
            len(labels) < 2
            or not all(LABEL.fullmatch(x) for x in labels)
            or labels[-1]
            in {
                "localhost",
                "internal",
                "local",
                "lan",
                "home",
                "onion",
                "arpa",
                "invalid",
                "test",
            }
            or not re.fullmatch("[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1])
        ):
            raise Unavailable("public")
    else:
        if not public_ip(str(literal)):
            raise Unavailable("public")
    authority = "[" + host + "]" if ":" in host else host
    if u.netloc.lower() not in (authority, authority + ":443"):
        raise Unavailable("address")
    path = u.path.rstrip("/")
    if (
        "//" in u.path
        or not re.fullmatch(r"(?:/[a-zA-Z0-9._~:+-]+)*", path)
        or any(chunk in (".", "..") for chunk in path.split("/"))
    ):
        raise Unavailable("address")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    if (
        not isinstance(model, str)
        or not 1 <= len(model) <= 192
        or not model.isprintable()
        or model != model.strip()
        or key in model
    ):
        raise Unavailable("model")
    return Api(host, path, model, key)


def resolve(host):
    rows = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not rows:
        raise Unavailable("network")
    addresses = []
    for family, _, _, _, sockaddr in rows:
        ip = sockaddr[0]
        if family not in (socket.AF_INET, socket.AF_INET6) or not public_ip(ip):
            raise Unavailable("public")
        addresses.append(ip)
    return next((ip for ip in addresses if ":" not in ip), addresses[0])


def address_for(api):
    if api.local_port is not None:
        return "127.0.0.1"
    try:
        return resolve(api.host)
    except (OSError, ValueError, UnicodeError):
        raise Unavailable("network") from None


def request(api, ip, data, deadline):
    local = api.local_port is not None and api.host == ip == "127.0.0.1"
    if not local and not public_ip(ip):
        raise Unavailable("public")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Unavailable("timeout")
    if local:
        c = HTTPConnection("127.0.0.1", api.local_port, timeout=min(10, remaining))
    else:
        c = HTTPSConnection(
            api.host,
            443,
            context=ssl.create_default_context(),
            timeout=min(10, remaining),
        )

    # Original hostname for SNI, certificate verification and Host. Dial a validated
    # numeric address directly, without a second DNS lookup or any proxy settings.
    def dial(*args, **kwargs):
        sock = socket.socket(
            socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM
        )
        try:
            sock.settimeout(min(10, remaining))
            sock.connect((ip, 443))
            return sock
        except BaseException:
            sock.close()
            raise

    if not local:
        c._create_connection = dial
    timer = None
    try:
        c.connect()
        sock = c.sock

        def close_slow_response():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Unavailable("timeout")
        sock.settimeout(remaining)
        timer = threading.Timer(remaining, close_slow_response)
        timer.daemon = True
        timer.start()
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if api.key:
            headers["Authorization"] = "Bearer " + api.key
        c.request(
            "POST",
            api.path,
            json.dumps(data, ensure_ascii=False).encode("utf8"),
            headers,
        )
        r = c.getresponse()
        if 300 <= r.status < 400:
            raise Unavailable("redirect")
        if r.status != 200:
            raise Unavailable(
                {
                    401: "key",
                    403: "key",
                    402: "funds",
                    429: "rate",
                    400: "request",
                    404: "request",
                    405: "request",
                    422: "request",
                }.get(r.status, "api")
            )
        raw = r.read(MAX_REPLY + 1)
        if len(raw) > MAX_REPLY or (api.key and api.key.encode() in raw):
            raise Unavailable("format")
        return json.loads(raw.decode("utf8"), object_pairs_hook=unique_fields)
    except ssl.SSLError:
        raise Unavailable("tls") from None
    except TimeoutError:
        raise Unavailable("timeout") from None
    except (OSError, HTTPException):
        raise Unavailable("network") from None
    except (ValueError, RecursionError):
        raise Unavailable("format") from None
    finally:
        if timer:
            timer.cancel()
        c.close()


def unique_fields(pairs):
    """Fail closed if the response contains conflicting copies of a field."""
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON field")
    return fields


def complete(api, ip, messages, deadline, *, test=False):
    # Keep the generic contract small. Apply provider-specific options only where
    # required for previously supported official non-thinking chat endpoints.
    data = dict(model=api.model, messages=messages, stream=False)
    if api.host == "api.openai.com" or api.model.lower().startswith(
        ("gpt-5", "gpt-6", "o1", "o3", "o4")
    ):
        data["max_completion_tokens"] = 256 if test else 1024
    else:
        data["max_tokens"] = 80 if test else 512
    if api.host == "api.deepseek.com" and api.model in (
        "deepseek-flash",
        "deepseek-v4-pro",
        "deepseek-v4-flash",
    ):
        data.update(
            thinking={"type": "disabled"}, response_format={"type": "json_object"}
        )
    elif api.host == "dashscope.aliyuncs.com" and api.model == "qwen-plus":
        data.update(enable_thinking=False, response_format={"type": "json_object"})
    if api.local_port is not None:
        # Local llama.cpp can constrain structure during decoding. Speech stays verbatim.
        data["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "utterance",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {"speech": {"type": "string"}},
                    "required": ["speech"],
                    "additionalProperties": False,
                },
            },
        }
    result = request(api, ip, data, deadline)
    try:
        choice = result["choices"][0]
        if choice.get("finish_reason") not in (None, "stop"):
            raise Unavailable("format")
        content = choice["message"]["content"]
        if not isinstance(content, str):
            raise Unavailable("format")
        fence = re.fullmatch(
            r"\s*\x60{3}(?:json)?\s*(.*?)\s*\x60{3}\s*", content, re.S | re.I
        )
        answer = json.loads(
            fence[1] if fence else content, object_pairs_hook=unique_fields
        )
        if (
            not isinstance(answer, dict)
            or set(answer) != {"speech"}
            or not isinstance(answer["speech"], str)
            or not answer["speech"].strip()
            or len(answer["speech"]) > 9000
            or (api.key and api.key in answer["speech"])
        ):
            raise Unavailable("format")
        answer["speech"].encode("utf8")
        usage = result.get("usage")
        if isinstance(usage, dict):
            counts = usage.get("prompt_tokens"), usage.get("completion_tokens")
            if all(type(n) is int and 0 < n <= 2000000 for n in counts):
                return answer, *counts
        return answer, None, None
    except (
        TypeError,
        ValueError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
    ):
        raise Unavailable("format") from None


def probe(api, deadline):
    messages = [
        {"role": "user", "content": '仅返回这个 JSON 对象，不加解释。{"speech":"OK"}'}
    ]
    complete(api, address_for(api), messages, deadline, test=True)
