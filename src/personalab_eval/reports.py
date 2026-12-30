"""A dependency-free report that renders all untrusted text as escaped data."""
from html import escape
import json
from pathlib import Path


LABELS = {"pass": "通过", "fail": "失败", "review": "待复核", "error": "执行出错"}


def _value(v):
    return escape(json.dumps(v, ensure_ascii=False, indent=2))


def _badge(s):
    return f'<b class="{s}">{LABELS[s]}</b>'


def _html(report):
    html = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>PersonaLab · Agent 评测报告</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6fa;color:#142b44;font:16px/1.65 system-ui,sans-serif}
main{max-width:1050px;margin:auto;padding:34px 16px}h1{font-size:29px;margin:6px 0}h2{font-size:18px}
small,footer{color:#536b81}section,details{border-radius:12px;background:white;padding:16px;margin:12px 0;border:1px solid #d6e0eb}
summary{cursor:pointer;font-weight:650}p,td,summary{overflow-wrap:anywhere;white-space:pre-wrap}
table{border-collapse:collapse;width:100%;table-layout:fixed}th,td{text-align:left;padding:8px;border-bottom:1px solid #e0e5ed;font-size:14px}
b{display:inline-block;padding:2px 9px;border-radius:6px;font-size:13px}.pass{color:#09634e;background:#dff6ec}
.fail,.error{color:#9f2635;background:#fee3e3}.review{background:#ffefc8;color:#84460e}
pre{background:#122640;padding:15px;border-radius:9px;color:#d6e1f3;overflow:auto;font-size:13px}
code{overflow-wrap:anywhere}article{border-top:1px solid #e2e8f1;margin-top:14px}footer{font-size:13px;margin:22px 0;overflow-wrap:anywhere}
@media(max-width:580px){th,td{font-size:12px;padding:5px}b{padding:2px 4px}details{padding:10px}}
</style><main><small>PERSONALAB　/　LOCAL EVALUATION</small><h1>Agent 行为评测</h1>''']
    n = len(report["trials"])
    count = sum(len(x["turns"]) for x in report["trials"])
    html.append(f'<p>{n} 场会话 · {count} 轮对话 · {sum(report["checks"].values())} 条已执行检查</p>')
    if "exploration" in report:
        info = report["exploration"]
        coverage = "　".join(f"{escape(k)} × {v}" for k, v in info["coverage"].items())
        not_seen = "、".join(map(escape, info["unvisited"]))
        html.append(f'<section><h2>主动探索</h2><p>{coverage or "未触发追问"}</p>'
                    f'<p>独立复跑 {sum(info["replays"].values())} 场 · 相同字段再次失败的路径 {info["reproduced"]} 条</p>'
                    '<small>初次探索按分支统计已完成的追问次数。独立复跑按失败轮次和字段核对结果。</small>'
                    f'<p>未触发的自定义分支　{not_seen or "无"}</p></section>')
    html.append('<section><table><tr><th>被测版本</th>' + ''.join(
        f'<th>{v}</th>' for v in LABELS.values()) + '</tr>')
    for variant, totals in report["by_variant"].items():
        html.append(f'<tr><td>{escape(variant)}</td>' + ''.join(
            f'<td>{totals[key]}</td>' for key in LABELS) + '</tr>')
    html.append('</table><small>按会话计数。缺少证据时标为待复核。展开每场可查看逐轮判据及状态。</small></section>')
    for trial in report["trials"]:
        title = escape(trial["title"] or trial["id"])
        status = trial["status"]
        html.append(f'<details{" open" if status != "pass" else ""}><summary>{_badge(status)}　'
                    f'{escape(trial["variant"])} · {title}　<small>{trial["seconds"]} s</small></summary>')
        html.append(f'<p>{escape(trial["persona"])}</p>')
        if "path" in trial:
            for p in trial["path"]:
                suffix = f' · {escape(str(p["value"]))}' if p["value"] is not None else ""
                html.append(f'<p>第 {p["after_turn"]} 轮后，从 {p["alternatives"]} 个候选中选中 '
                            f'<code>{escape(p["id"])}{suffix}</code>　'
                            f'<small>{escape("、".join(p["matched"]))}</small></p>')
            if trial["blocked_by_missing"]:
                html.append('<p>条件缺证据　' + escape("、".join(trial["blocked_by_missing"])) + '</p>')
            if trial["stop"] == "no-eligible-probe":
                html.append('<p>没有更多满足条件的追问。</p>')
            for attempt, replay in enumerate(trial["replays"], 1):
                badge = "再次失败于相同检查项" if replay["same_failure"] else "未确认相同失败"
                html.append(f'<details><summary>独立复跑 {attempt}　{_badge(replay["status"])} {badge}</summary>'
                            f'<pre>{_value(replay)}</pre></details>')
        if "error" in trial:
            html.append(f'<pre>{_value(trial["error"])}</pre>')
        if "blocked" in trial:
            html.append('<p>复跑的前置条件未满足，已停止发送后续消息。</p>'
                        f'<pre>{_value(trial["blocked"])}</pre>')
        for row in trial["turns"]:
            html.append(f'<article><h2>第 {row["turn"]} 轮　{_badge(row["status"])}</h2>'
                        f'<p>用户　{escape(row["message"])}</p><p>助手　{escape(row["reply"])}</p>'
                        '<table><tr><th>字段</th><th>期望</th><th>实际</th><th>判定</th></tr>')
            for check in row["checks"]:
                expected = check.get("reference", check["expected"])
                html.append(f'<tr><td>{escape(check["field"])}</td><td>{_value(expected)}</td>'
                            f'<td>{_value(check["actual"])}</td><td>{_badge(check["status"])}</td></tr>')
            evidence = {k: row[k] for k in ("actions", "before", "state")}
            html.append(f'</table><details><summary>工具记录和业务快照</summary><pre>{_value(evidence)}</pre></details></article>')
        html.append('</details>')
    html.append(f'<footer>运行时间 {escape(report["started_utc"])}　·　题卡 SHA-256 {escape(report["deck_sha256"])}</footer></main></html>')
    return "\n".join(html)


def write_report(report, output):
    path = Path(output)
    path.mkdir(parents=True, exist_ok=True)
    (path / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (path / "report.html").write_text(_html(report), encoding="utf-8")
    if "exploration" in report:
        from .exploration import replay_cases
        for name, failures in (("replay", False), ("failures", True)):
            deck = replay_cases(report, failures)
            (path / f"{name}.json").write_text(json.dumps(deck, ensure_ascii=False, indent=2,
                                                           allow_nan=False) + "\n", encoding="utf-8")
    return path
