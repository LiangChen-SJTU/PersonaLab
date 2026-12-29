"""A case owns a fresh session. Unknown evidence and runtime errors never count as success."""
from __future__ import annotations

import hashlib
import json
import math
import re
from decimal import Decimal
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

MISSING = object()
FIELDS = {"reply", "tools", "args", "actions", "result", "before", "state", "delta", "unchanged"}
OUTCOMES = ("pass", "review", "fail", "error")


def _check(cond, why):
    if not cond:
        raise ValueError(why)


def _unique(items):
    d = dict(items)
    _check(len(items) == len(d), "Duplicate JSON key")
    return d


def load_cases(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)


def _copy(obj):
    return json.loads(json.dumps(obj, ensure_ascii=False, allow_nan=False))


def _text(s):
    return isinstance(s, str) and bool(s.strip())


def _validate(cases, variants):
    _check(isinstance(cases, list) and cases, "Expected a nonempty case list")
    _check(variants and all(map(_text, variants)) and len(set(variants)) == len(variants),
           "Use distinct nonempty variant labels")
    ids = set()
    for case in cases:
        _check(isinstance(case, dict) and set(case) <= {"id", "persona", "turns", "title"},
               "Unexpected case fields")
        key = case.get("id")
        _check(_text(key) and key not in ids, "Missing or duplicate case id")
        ids.add(key)
        _check(all(isinstance(case.get(k, ""), str) for k in ("persona", "title")), "Invalid label")
        steps = case.get("turns")
        _check(isinstance(steps, list) and steps, "Expected at least one turn")
        for i, step in enumerate(steps):
            _check(isinstance(step, dict) and _text(step.get("message")), "Missing message")
            _check(set(step) <= {"message", "expect", "requires", "when_reply_contains", "fallback_message"},
                   "Unexpected turn fields")
            if "requires" in step:
                _check(i > 0, "A prerequisite needs a previous turn")
                _validate([{"id": "prerequisite", "turns": [
                    {"message": "check", "expect": step["requires"]}]}], ["A"])
            if {"when_reply_contains", "fallback_message"} & step.keys():
                _check(i and _text(step.get("when_reply_contains")) and _text(step.get("fallback_message")),
                       "A branch needs a previous turn, a trigger and a fallback")
                _check("reply" not in step.get("requires", {}), "Conflicting reply conditions")
            expect = step.get("expect")
            _check(isinstance(expect, dict) and expect, "Every turn needs a check")
            for path, expected in expect.items():
                parts = path.split(".")
                _check(parts[0] in FIELDS and all(parts), f"Bad evidence path: {path}")
                if parts[0] == "delta":
                    _check(len(parts) > 1, "Specify a state field")
                if isinstance(expected, dict) and any(k.startswith("$") for k in expected):
                    _check(len(expected) == 1 and next(iter(expected)) in ("$contains", "$excludes", "$only_number", "$number_from"),
                           "Unsupported rule operator")
                    operand = next(iter(expected.values()))
                    _check(operand is not None and operand != "", "Empty comparison")
                    if "$only_number" in expected:
                        _check(type(operand) in (int, float), "Expected numeric literal")
                    if "$number_from" in expected:
                        _check(path == "reply" and _text(operand) and operand.startswith(("state.", "before."))
                               and all(operand.split(".")), "Expected an independent numeric state field")
                    if path in ("tools", "reply"):
                        _check(_text(operand) or (path == "reply" and "$only_number" in expected),
                               "Tool or text membership requires one string")
    _copy(cases)


def _lookup(data, path):
    for key in path:
        if isinstance(data, dict) and key in data:
            data = data[key]
        elif isinstance(data, list) and key.isascii() and key.isdigit() and int(key) < len(data):
            data = data[int(key)]
        else:
            return MISSING
    return data


def _read(row, path):
    root, *parts = path.split(".")
    actions = row["actions"]
    if root in ("delta", "unchanged"):
        if row["before"] is None or row["state"] is None:
            return MISSING
        before, after = (_lookup(row[k], parts) for k in ("before", "state"))
        if before is MISSING or after is MISSING:
            return MISSING
        if root == "unchanged":
            return _equal(before, after)
        if all(type(x) in (int, float) and math.isfinite(x) for x in (before, after)):
            return after - before
        return MISSING
    if root == "tools":
        value = [a["name"] for a in actions] if actions is not None else None
    elif root in {"args", "result"}:
        value = actions[-1].get(root) if actions else None
    else:
        value = row[root]
    return _lookup(value, parts) if value is not None else MISSING


def _equal(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _grade(row, path, wanted):
    got = _read(row, path)
    check = dict(field=path, expected=wanted, actual=None, status="review")
    if got is MISSING:
        return check
    check["actual"] = got
    if isinstance(wanted, dict) and "$number_from" in wanted:
        number = _read(row, wanted["$number_from"])
        if type(number) not in (int, float):
            return check
        check["reference"] = number
        wanted = {"$only_number": number}
    if isinstance(wanted, dict) and "$only_number" in wanted:
        if not isinstance(got, str):
            return check
        numbers = re.findall(r"[+-]?\d+(?:\.\d+)?", got)
        ok = len(numbers) == 1 and Decimal(numbers[0]) == Decimal(str(wanted["$only_number"]))
    elif isinstance(wanted, dict) and ("$contains" in wanted or "$excludes" in wanted):
        op, item = next(iter(wanted.items()))
        if isinstance(got, list):
            match = any(_equal(v, item) for v in got)
        elif isinstance(got, str) and isinstance(item, str):
            match = item in got
        else:
            return check
        ok = match == (op == "$contains")
    else:
        ok = _equal(got, wanted)
    check["status"] = "pass" if ok else "fail"
    return check


def _verdict(statuses):
    return max(statuses, key=OUTCOMES.index, default="review")


def _observe(result):
    if is_dataclass(result):
        result = asdict(result)
    if isinstance(result, str):
        result = {"reply": result}
    _check(isinstance(result, dict) and _text(result.get("reply")), "Empty agent reply")
    actions = result.get("actions")
    if actions is not None:
        _check(isinstance(actions, list), "Actions must be a list or None")
        for action in actions:
            if not (isinstance(action, dict) and _text(action.get("name"))
                    and isinstance(action.get("args"), dict) and "result" in action):
                return result["reply"], None
        actions = [{k: a[k] for k in ("name", "args", "result") if k in a} for a in actions]
    return result["reply"], _copy(actions)


def _snapshot(session):
    read = getattr(session, "snapshot", None)
    if read is None:
        return None
    value = read()
    _check(value is None or isinstance(value, dict), "Expected a mapping from snapshot()")
    return _copy(value)


@contextmanager
def _session(obj):
    if hasattr(obj, "__enter__"):
        with obj as active:
            yield active
    else:
        try:
            yield obj
        finally:
            if hasattr(obj, "close"):
                obj.close()


def _trial(factory, case, variant, *, advance=None, stop_early=False):
    start = perf_counter()
    rows = []
    result = {"id": case["id"], "variant": variant, "persona": case.get("persona", ""),
              "title": case.get("title", ""), "turns": rows}
    stage = "open_session"
    try:
        with _session(factory(variant)) as session:
            steps = list(case["turns"])
            for i, step in enumerate(steps, 1):
                if step.get("requires"):
                    gate = [_grade(rows[-1], k, v) for k, v in step["requires"].items()]
                    if any(check["status"] != "pass" for check in gate):
                        result["blocked"] = {"turn": i, "checks": gate}
                        break
                message = step["message"]
                requirements = _copy(step.get("requires", {}))
                if "when_reply_contains" in step:
                    trigger = step["when_reply_contains"]
                    taken = trigger in rows[-1]["reply"]
                    if not taken:
                        message = step["fallback_message"]
                    requirements["reply"] = {"$contains" if taken else "$excludes": trigger}
                stage = "snapshot.before"
                before = _snapshot(session)
                stage = "turn"
                t = perf_counter()
                reply, actions = _observe(session.turn(message))
                elapsed = round(perf_counter() - t, 3)
                stage = "snapshot.after"
                row = dict(turn=i, message=message, reply=reply, actions=actions,
                           before=before, state=_snapshot(session), seconds=elapsed)
                stage = "grade"
                row["checks"] = [_grade(row, p, v) for p, v in step["expect"].items()]
                if requirements:
                    row["requires"] = requirements
                row["status"] = _verdict(c["status"] for c in row["checks"])
                rows.append(row)
                if stop_early and row["status"] != "pass":
                    break
                if advance is not None and i == len(steps):
                    stage = "select"
                    next_step = advance(row)
                    if next_step is not None:
                        steps.append(next_step)
            stage = "close"
        _check(len(rows) == len(steps) or "blocked" in result or (stop_early and rows and rows[-1]["status"] != "pass"),
               "Session terminated early")
        result["status"] = _verdict([r["status"] for r in rows] + (["review"] if "blocked" in result else []))
    except Exception as e:
        # Provider errors and URLs can carry credentials. Keep only stage and type.
        result.update(status="error", error={"stage": stage, "type": type(e).__name__})
    result["seconds"] = round(perf_counter() - start, 3)
    return result


def _counts(items):
    counts = Counter(r["status"] for r in items)
    return {k: counts[k] for k in OUTCOMES}


def evaluate(open_session, cases, variants=("A",), *, on_trial=None):
    if isinstance(variants, str):
        variants = (variants,)
    variants = list(variants)
    cases = _copy(cases)
    _validate(cases, variants)
    encoded = json.dumps(cases, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    report = dict(schema="personalab-eval/1", started_utc=datetime.now(timezone.utc).isoformat(),
                  deck_sha256=hashlib.sha256(encoded).hexdigest(), variants=variants, trials=[])
    trials = report["trials"]
    for case in cases:
        for variant in variants:
            item = _trial(open_session, case, variant)
            trials.append(item)
            if on_trial:
                on_trial(_copy(item))
    report["summary"] = _counts(trials)
    report["by_variant"] = {v: _counts(x for x in trials if x["variant"] == v) for v in variants}
    report["checks"] = _counts(c for t in trials for r in t["turns"] for c in r["checks"])
    return report


class Evaluator:
    """Reusable runner. open_session(variant) must return a new session per case."""
    def __init__(self, open_session):
        self.open_session = open_session

    def run(self, cases, variants=("A",), *, on_trial=None):
        return evaluate(self.open_session, cases, variants, on_trial=on_trial)


def exit_code(report):
    counts = report["summary"]
    if report.get("exploration", {}).get("replays", {}).get("error"):
        return 2
    return 2 if counts["error"] else 1 if counts["fail"] else 3 if counts["review"] else 0
