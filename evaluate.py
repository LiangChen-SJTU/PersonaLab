"""Audit the bundled synthetic transcripts offline. No model or secret required."""

import json
from persona.config import ROOT
from persona.portraits import materials, validate, AXES, TOPICS


def read(filename):
    return json.loads((ROOT / "examples" / filename).read_text("utf8"))


def verify(ok, message):
    if not ok:
        raise ValueError(message)


def audit(people, turns):
    """Compare the original request and displayed reply with an independent reconstruction."""
    history = []
    ids = {p["id"] for p in people}
    for index, turn in enumerate(turns, 1):
        text, actors = validate({"people": people, "text": turn["text"]})
        verify(actors == people, "样例画像不是标准格式")
        verify(
            set(turn["reply"]) == set(turn["materials"]) == ids,
            f"第 {index} 轮缺少人物",
        )
        verify(len(turn["answers"]) == len(ids), f"第 {index} 轮人数有误")
        for p, answer in zip(people, turn["answers"], strict=True):
            key = p["id"]
            mark = f"第 {index} 轮 · {p['name']}"
            expected = materials(p, history, text)
            actual = turn["materials"][key]
            verify(
                actual == expected and list(actual["人物"]) == [key],
                mark + " 输入不匹配",
            )
            verify(len(actual["此前对话"]) == index - 1, mark + " 历史长度有误")
            verify(
                answer["id"] == key and answer["name"] == p["name"],
                mark + " 身份不匹配",
            )
            verify(
                turn["reply"][key] == {"speech": answer["speech"]}
                and answer["speech"].strip(),
                mark + " 回答不一致或为空",
            )
        history.append(turn)
    return len(ids) * len(turns)


def check():
    sample = read("old_street.json")
    verify(
        list(AXES) == sample["axes"] and list(TOPICS) == sample["topics"],
        "样例维度与程序不一致",
    )
    verify(len(sample["turns"]) == 3, "样例回合数不符")
    n = audit(sample["people"], sample["turns"])
    print(f"老街故事集  {n}/{n} 份输入仅含本人资料与本人历史，回答与记录一致。")
    records = read("context_comparison.json")
    for arm, rows in records.items():
        verify(
            [r["question"] for r in rows] == [t["text"] for t in sample["turns"]],
            "对照问题不一致",
        )
        print(
            f"{arm:10}  {sum(r['calls'] for r in rows)} 次请求，三轮网页耗时合计 {sum(r['http_ms'] for r in rows) / 1000:.3f} 秒"
        )
    case = read("local_run.json")
    verify(len(case["turns"]) == 2, "本机实测应有两轮记录")
    n = audit(case["people"], case["turns"])
    print(f"本机实测  {n}/{n} 份记录通过核验。")
    print("检查覆盖输入隔离和原话保留。人物是否可信，需要结合资料人工判断。")


if __name__ == "__main__":
    check()
