"""Validate each portrait and construct the exact input for just one person."""

AXES = ("成长", "安稳", "关系", "自由", "收入", "体验")
TOPICS = ("未分类", "职业", "关系", "消费", "出行", "学习", "金钱", "生活")
IDENTITIES = tuple(
    {"id": name, "avatar": i} for i, name in enumerate(("lin", "chen", "su"))
)


def validate(request):
    text, actors = request["text"], request["people"]
    if not (isinstance(text, str) and text.strip() and len(text) <= 500):
        raise ValueError("请输入 1 到 500 字的情境、问题或补充信息。")
    if not isinstance(actors, list) or len(actors) != len(IDENTITIES):
        raise ValueError("请检查参与对话的人物。")
    clean = []
    for person, ref in zip(actors, IDENTITIES):
        if (
            not isinstance(person, dict)
            or person.get("id") != ref["id"]
            or not isinstance(person.get("memories"), list)
            or len(person["memories"]) > 12
        ):
            raise ValueError("请检查画像，每人最多 12 条经历。")
        profile = dict(id=ref["id"], avatar=ref["avatar"])
        if "weights" in person:
            values = person["weights"]
            if (
                not isinstance(values, list)
                or len(values) != len(AXES)
                or any(type(v) is not int or not 0 <= v <= 100 for v in values)
            ):
                raise ValueError("请为六项偏好分别填写 0 到 100 的整数。")
            profile["weights"] = list(values)
        for field, limit in (
            ("name", 24),
            ("role", 40),
            ("bio", 450),
            ("priorities", 240),
            ("voice", 240),
        ):
            value = person.get(field, ref.get(field, ""))
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError("人物资料格式有误或过长。")
            profile[field] = value
        if not profile["name"].strip() or not profile["bio"].strip():
            raise ValueError("请填写每个人的姓名和小传。")
        memories = []
        for j, m in enumerate(person["memories"]):
            if not (
                isinstance(m, dict)
                and m.get("topic") in TOPICS
                and type(m.get("feedback")) is int
                and m["feedback"] in [-1, 0, 1]
                and isinstance(m.get("text"), str)
                and m["text"].strip()
                and len(m["text"]) <= 400
                and isinstance(m.get("choice"), str)
                and len(m["choice"]) <= 80
            ):
                raise ValueError("经历字段不完整或过长。")
            memories.append(
                dict(
                    id=f"m{j}",
                    **{k: m[k] for k in ("choice", "text", "topic", "feedback")},
                )
            )
        clean.append(dict(profile, memories=memories))
    return text, clean


def materials(actor, history, text):
    """Build only this actor's input. Names need not be unique."""
    key = actor["id"]
    profile = {"姓名": actor["name"], "小传": actor["bio"]}
    for field, label in (
        ("role", "身份或特点"),
        ("priorities", "看重的事"),
        ("voice", "说话习惯或原话"),
    ):
        if actor.get(field):
            profile[label] = actor[field]
    if "weights" in actor:
        profile["六维偏好"] = dict(zip(AXES, actor["weights"], strict=True))
    profile["过往经历"] = [
        {
            "领域": item["topic"],
            "经历原文": item["text"],
            "当时的行动": item["choice"],
            "事后感受": {-1: "后悔", 0: "未知", 1: "满意"}[item["feedback"]],
        }
        for item in actor["memories"]
    ]
    previous = []
    for turn in history:
        own = [a["speech"] for a in turn["answers"] if a["id"] == key]
        if len(own) != 1:
            raise ValueError("人物对话记录不完整，请开始新模拟。")
        previous.append({"对方说": turn["text"], "本人的原话": own[0]})
    return {
        "人物": {key: profile},
        "此前对话": previous,
        "对方这次说": text,
    }
