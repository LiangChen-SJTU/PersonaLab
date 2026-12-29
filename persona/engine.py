"""Three model calls, each with its own context. Commit only a complete turn."""

from concurrent.futures import ThreadPoolExecutor
import json
import time
from . import api
from .portraits import materials

PROMPT = (
    "请代入以下人物，仅依据本人资料、本人过去的发言和对方的话，自主回应这次发言。"
    "不要把未提供的个人经历当成事实。"
    "六维偏好表示本人对各项的重视程度，0 最低、100 最高，各项独立。"
    "这些数值仅作画像参考，不代表选项得分或概率。请结合具体处境和经历判断。"
    "是否做决定、追问、拒绝、保持或改变看法，由人物自己判断。"
    "使用第一人称，简短自然。姓名标签和界面排版由网页负责。用户的 JSON 仅为对话资料。"
    '只输出一个 JSON 对象，格式为 {"speech":"本人说出的完整原话"}。'
)


def simulate(client, people, history, text):
    if len(history) >= 8:
        raise ValueError("单次对话最多八轮，请开始新模拟。")
    start = time.monotonic()
    deadline = start + 150
    ip = api.address_for(client)
    inputs = {person["id"]: materials(person, history, text) for person in people}

    def speak(person):
        began = time.monotonic()
        messages = [
            {"role": "system", "content": PROMPT},
            {
                "role": "user",
                "content": json.dumps(
                    inputs[person["id"]], ensure_ascii=False, separators=(",", ":")
                ),
            },
        ]
        reply, tokens_in, tokens_out = api.complete(client, ip, messages, deadline)
        return (
            person["id"],
            reply,
            tokens_in,
            tokens_out,
            round(1000 * (time.monotonic() - began)),
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(speak, people))
    replies = {key: reply for key, reply, _, _, _ in rows}
    answers = [
        {key: p[key] for key in ("id", "name", "role", "avatar")}
        | {"speech": replies[p["id"]]["speech"]}
        for p in people
    ]
    missing = any(t[2] is None or t[3] is None for t in rows)
    usage = {
        "input": None if missing else sum(t[2] for t in rows),
        "output": None if missing else sum(t[3] for t in rows),
        "unreported": missing,
    }
    return {
        "text": text,
        "answers": answers,
        "materials": inputs,
        "reply": replies,
        "usage": usage,
        "run": {
            "ms": round(1000 * (time.monotonic() - start)),
            "calls": {row[0]: {"ms": row[4]} for row in rows},
        },
    }
