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
        if "error" in trial:
            html.append(f'<pre>{_value(trial["error"])}</pre>')
        for row in trial["turns"]:
            html.append(f'<article><h2>第 {row["turn"]} 轮　{_badge(row["status"])}</h2>'
                        f'<p>用户　{escape(row["message"])}</p><p>助手　{escape(row["reply"])}</p>'
                        '<table><tr><th>字段</th><th>期望</th><th>实际</th><th>判定</th></tr>')
            for check in row["checks"]:
                html.append(f'<tr><td>{escape(check["field"])}</td><td>{_value(check["expected"])}</td>'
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
    return path
