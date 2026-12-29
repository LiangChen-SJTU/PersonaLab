"""Behavioral checks for the public local runner. No live credentials or network."""
from contextlib import redirect_stdout, redirect_stderr, contextmanager
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from personalab_eval import Evaluator, evaluate, exit_code, load_cases, write_report
from personalab_eval.cli import main
from personalab_eval.discovery import scan


ROOT = Path(__file__).resolve().parents[1]


def deck(expect):
    return [{"id": "t", "turns": [{"message": "Please wait", "expect": expect}]}]


class LocalTests(unittest.TestCase):
    def test_pip_target_data_and_windows_line_endings(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            base = Path(tmp)
            src = base / "share/personalab/skills/personalab-eval"
            (src / "agents").mkdir(parents=True)
            (src / "SKILL.md").write_bytes(b"example\n")
            (src / "agents/openai.yaml").write_bytes(b"interface: {}\n")
            args = ["install-skill", "--dir", str(base / "store")]
            with patch("personalab_eval.cli.__file__", str(base / "personalab_eval/cli.py")):
                self.assertEqual(main(args), 0)
                path = base / "store/personalab-eval/SKILL.md"
                path.write_bytes(b"example\r\n")
                self.assertEqual(main(args), 0)
                self.assertEqual(path.read_bytes(), b"example\r\n")

    def test_incomplete_actions(self):
        session = Mock(snapshot=None, turn=Mock(return_value={"reply": "ok", "actions": [{"name": "book"}]}))
        self.assertEqual(exit_code(evaluate(lambda _: session, deck({"tools": ["book"]}))), 3)
        with self.assertRaises(ValueError):
            evaluate(lambda _: session, deck({"tools": {"$excludes": ["book"]}}))

    def test_numeric_bounds(self):
        for text, code in [("10 秒", 0), ("100", 1), ("10 或 30", 1), ("-10", 1)]:
            session = Mock(snapshot=None, turn=Mock(return_value=text))
            self.assertEqual(exit_code(evaluate(lambda _: session, deck({"reply": {"$only_number": 10}}))), code)

    def test_explicit_null_and_absence(self):
        s = Mock(snapshot=Mock(return_value={"note": None}), turn=Mock(return_value="ok"))
        r = evaluate(lambda _: s, deck({"state.note": None, "state.missing": None}))
        self.assertEqual((r["checks"]["pass"], r["checks"]["review"]), (1, 1))

    def test_replacement_is_not_retention(self):
        s = Mock(snapshot=Mock(side_effect=[{"id": 1}, {"id": 2}]), turn=Mock(return_value="ok"))
        self.assertEqual(exit_code(evaluate(lambda _: s, deck({"unchanged.id": True}))), 1)

    def test_skill_respects_local_files(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            argv = ["install-skill", "--dir", tmp]
            self.assertEqual(main(argv), 0)
            self.assertEqual(main(argv), 0)
            path = Path(tmp, "personalab-eval", "SKILL.md")
            path.write_text("edited")
            self.assertEqual(main(argv), 2)
            self.assertEqual(main(argv + ["--upgrade"]), 2)
            self.assertEqual(path.read_text(), "edited")

    def test_missing_tools_are_unknown(self):
        for returned in ["OK", {"reply": "OK", "actions": None}]:
            session = Mock(turn=Mock(return_value=returned), snapshot=None)
            r = evaluate(lambda _: session, deck({"tools": []}))
            self.assertEqual(exit_code(r), 3)
            self.assertEqual(r["checks"]["review"], 1)
            session.close.assert_called_once()

    def test_missing_snapshot_does_not_use_tool_claim(self):
        session = Mock(snapshot=None)
        session.turn.return_value = {"reply": "done", "state": {"count": 1}, "actions": []}
        r = evaluate(lambda _: session, deck({"state.count": 1, "tools": []}))
        self.assertEqual(r["checks"]["pass"], 1)
        self.assertEqual(r["checks"]["review"], 1)

    def test_strict_types_and_known_failure_survives_unknown(self):
        s = Mock(snapshot=Mock(return_value={"count": True}), turn=Mock(return_value="ok"))
        r = evaluate(lambda _: s, deck({"state.count": 1, "args.key": "x"}))
        self.assertEqual(exit_code(r), 1)
        self.assertEqual(r["checks"]["fail"], 1)
        self.assertEqual(r["checks"]["review"], 1)

    def test_action_order_and_nested_fields(self):
        s = Mock(snapshot=None)
        s.turn.return_value = {"reply": "ok", "actions": [
            {"name": "query", "args": {"k": "x"}, "result": {"found": True}},
            {"name": "save", "args": {"units": 2}, "result": "draft"}]}
        report = evaluate(lambda _: s, deck({
            "tools": ["query", "save"], "actions.0.result.found": True,
            "args.units": 2, "result": "draft", "tools.1": "save",
            "reply": {"$excludes": "published"}}))
        self.assertEqual(report["checks"]["pass"], 6)
        self.assertEqual(exit_code(report), 0)

    def test_session_isolation_snapshots_and_hidden_rubric(self):
        messages = []
        finished = []

        class Session:
            def __init__(self):
                self.obj = {"n": 0}

            def snapshot(self):
                return self.obj

            def turn(self, msg):
                messages.append(msg)
                self.obj["n"] += 1
                return "what time?"

        @contextmanager
        def factory(variant):
            yield Session()
            finished.append(variant)

        cases = deck({"before.n": 0, "state.n": 1, "delta.n": 1})
        cases[0]["persona"] = "secret motivation"
        cases[0]["turns"].append({"message": "morning", "when_reply_contains": "time",
                                   "fallback_message": "later", "expect": {"before.n": 1}})
        r = Evaluator(factory).run(cases, ["A", "B"])
        self.assertEqual(r["summary"]["pass"], 2)
        self.assertEqual(messages, ["Please wait", "morning"] * 2)
        self.assertEqual(finished, ["A", "B"])

    def test_error_keeps_partial_evidence_and_hides_exception_body(self):
        s = Mock(snapshot=None)
        s.turn.side_effect = ["ok", RuntimeError("SENSITIVE")]
        case = deck({"reply": "ok"})
        case[0]["turns"] *= 2
        r = evaluate(lambda _: s, case)
        self.assertEqual(exit_code(r), 2)
        self.assertNotIn("SENSITIVE", json.dumps(r))
        self.assertEqual(len(r["trials"][0]["turns"]), 1)
        s.close.assert_called_once()

    def test_decks_checked_before_adapter(self):
        factory = Mock()
        for bad in [[], deck({}), deck({"typo": 1}), deck({"reply": {"$bad": 1}}),
                    deck({"state.total": float("nan")}), deck({"reply": "x"}) * 2]:
            with self.assertRaises(ValueError):
                evaluate(factory, bad)
        factory.assert_not_called()

    def test_scan_only_parses(self):
        with TemporaryDirectory() as root:
            p = Path(root)
            (p / "a.py").write_text("raise Exception()\nasync def chat(): pass\n")
            (p / "broken.py").write_text("???")
            found = scan(p)
            self.assertEqual(found["skipped"], 1)
            self.assertEqual(found["candidates"][0]["symbol"], "chat")

    def test_escaping(self):
        session = Mock(snapshot=None, turn=Mock(return_value="<script>test</script>"))
        with TemporaryDirectory() as root:
            r = evaluate(lambda _: session, deck({"reply": "hi"}))
            path = write_report(r, root)
            page = (path / "report.html").read_text(encoding="utf8")
            self.assertNotIn("<script>", page)
            self.assertIn("&lt;script&gt;", page)
            self.assertEqual(load_cases(path / "report.json"), r)

    def test_cli_negative_control(self):
        with TemporaryDirectory() as root, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            cmd = ["run", "--adapter", str(ROOT / "examples/desk_agent.py"),
                   "--cases", str(ROOT / "examples/desk_cases.json"), "--out", root]
            self.assertEqual(main(cmd), 0)
            self.assertEqual(main(cmd + ["--variant", "A", "--variant", "B"]), 1)
            data = load_cases(Path(root) / "report.json")
            self.assertEqual(data["by_variant"]["B"]["fail"], 1)
            self.assertEqual(data["by_variant"]["A"]["pass"], 1)
            self.assertEqual(main(cmd + ["--variant", "A", "--variant", "A"]), 2)
