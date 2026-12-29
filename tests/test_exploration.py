from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from personalab_eval import explore, exit_code, load_cases, replay_cases, write_report
from personalab_eval.cli import main
from personalab_eval.exploration import validate_plan

ROOT = Path(__file__).resolve().parents[1]
SEEDS = [{"id": "start", "turns": [{"message": "start", "expect": {"state.n": 1}}]}]


class Agent:
    def __init__(self, faulty=False):
        self.n = 0
        self.seen = []
        self.faulty = faulty
        self.closed = False

    def turn(self, message):
        self.seen.append(message)
        if message == "start" or self.faulty:
            self.n += 1
        return {"reply": f"count {self.n}", "actions": [{"name": "check", "args": {}, "result": "ok"}]}

    def snapshot(self):
        return {"n": self.n}

    def close(self):
        self.closed = True


class ExplorationTests(unittest.TestCase):
    def test_builtin_detects_added_keys(self):
        s = Mock(snapshot=Mock(side_effect=[{"n": 1}] * 3 + [{"n": 1, "x.y": True}]),
                 turn=Mock(return_value="OK"))
        out = explore(lambda _: s, SEEDS)
        self.assertEqual(exit_code(out), 1)

    def test_no_leak_and_gate_on_replay(self):
        seed = [{"id": "branch", "turns": [
            {"message": "A", "expect": {"tools": []}},
            {"message": "HIDDEN", "when_reply_contains": "go", "fallback_message": "wait",
             "expect": {"tools": []}}]}]
        def answer(s):
            return {"reply": s, "actions": []}
        first = Mock(turn=Mock(side_effect=[answer("stop"), answer("OK"), answer("OK")]),
                     snapshot=Mock(side_effect=[{"n": 1}]*5 + [{"n": 2}]))
        second = Mock(turn=Mock(return_value=answer("go")), snapshot=Mock(return_value={"n": 1}))
        out = explore(Mock(side_effect=[first, second]), seed, rechecks=1)
        self.assertNotIn("HIDDEN", str(first.turn.call_args_list))
        self.assertEqual(second.turn.call_count, 1)
        self.assertEqual(out["exploration"]["reproduced"], 0)
        self.assertEqual(out["exploration"]["replays"]["review"], 1)

    def test_coverage_only_counts_completed_probes(self):
        s = Mock(snapshot=Mock(side_effect=[{"n": 1}, {"n": 1}, RuntimeError()]),
                 turn=Mock(return_value="ok"))
        out = explore(lambda _: s, SEEDS)
        self.assertEqual(exit_code(out), 2)
        self.assertEqual(out["exploration"]["coverage"], {})

    def test_null_profile_does_not_import_adapter(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            flag = Path(tmp) / "marker"
            adapter = Path(tmp) / "unsafe.py"
            adapter.write_text(f"open({str(flag)!r}, 'w').close()")
            path = Path(tmp) / "null.json"
            path.write_text("null")
            code = main(["explore", "--cases", str(ROOT / "examples/desk_cases.json"),
                         "--profile", str(path), "--adapter", str(adapter)])
            self.assertEqual(code, 2)
            self.assertFalse(flag.exists())

    def test_numeric_prompt_and_guarded_replay(self):
        p = {"probes": [{"id": "edge", "values": [1], "when": {"reply": "ok"},
                         "message": "{value}", "expect": {"state.n": 0}}]}
        a = Mock(snapshot=Mock(return_value={"n": 1}), turn=Mock(return_value="ok"))
        b = Mock(snapshot=Mock(return_value={"n": 1}), turn=Mock(return_value="different"))
        out = explore(Mock(side_effect=[a, b]), SEEDS, profile=p, rechecks=1)
        self.assertEqual(a.turn.call_args.args, ("1",))
        self.assertEqual(b.turn.call_count, 1)
        self.assertEqual(out["exploration"]["replays"]["review"], 1)
        self.assertEqual(replay_cases(out)[0]["turns"][1]["requires"], {"reply": "ok"})

    def test_decision_requires_observed_tool_and_state(self):
        profile = {"probes": [
            {"id": "missing", "when": {"state.not_seen": 0}, "message": "never", "expect": {"state.n": 1}},
            {"id": "wrong", "when": {"state.n": 0}, "message": "never", "expect": {"state.n": 1}},
            {"id": "selected", "when": {"tools": ["check"], "state.n": 1}, "message": "read",
             "expect": {"reply": {"$number_from": "state.n"}}},
            {"id": "next", "after": ["selected"], "when": {"reply": {"$contains": "count"}},
             "message": "again", "expect": {"unchanged.n": True}}]}
        agent = Agent()
        out = explore(lambda _: agent, SEEDS, profile=profile)
        self.assertEqual(exit_code(out), 0)
        self.assertEqual(agent.seen, ["start", "read", "again"])
        self.assertTrue(agent.closed)
        self.assertEqual(out["trials"][0]["blocked_by_missing"], ["missing"])
        self.assertEqual(out["exploration"]["unvisited"], ["missing", "wrong"])
        self.assertEqual(out["trials"][0]["turns"][1]["checks"][0]["reference"], 1)

    def test_expansion_prefers_new_values(self):
        p = {"probes": [{"id": "edge", "values": [3, 31],
                         "message": "try {value}", "expect": {"delta.n": 0}}]}
        out = explore(lambda _: Agent(), SEEDS, budget=2, depth=1, profile=p)
        self.assertEqual([x["turns"][-1]["message"] for x in out["trials"]], ["try 3", "try 31"])

    def test_frozen_path_gets_a_clean_session(self):
        pool = [Agent(True), Agent(True), Agent(False)]
        factory = Mock(side_effect=pool)
        out = explore(factory, SEEDS, rechecks=2)
        first = out["trials"][0]
        self.assertEqual(exit_code(out), 1)
        self.assertEqual(len(first["turns"]), 2)
        self.assertEqual([r["same_failure"] for r in first["replays"]], [True, False])
        self.assertTrue(all(a.closed and a.seen == pool[0].seen for a in pool))
        self.assertEqual(len(replay_cases(out, True)), 1)
        self.assertEqual(out["summary"]["fail"], 1)
        self.assertEqual(out["exploration"]["reproduced"], 1)
        self.assertEqual(out["exploration"]["replays"]["pass"], 1)

    def test_unobserved_state_never_counts_as_probed(self):
        agent = Mock(snapshot=None, turn=Mock(return_value="ok"))
        cases = [{"id": "chat", "turns": [{"message": "hello", "expect": {"reply": "ok"}}]}]
        out = explore(lambda _: agent, cases)
        self.assertEqual(exit_code(out), 3)
        self.assertEqual(out["trials"][0]["path"], [])
        self.assertEqual(out["trials"][0]["stop"], "no-eligible-probe")

    def test_seed_failure_stops_followups(self):
        s = Agent()
        seed = [{"id": "m", "turns": [{"message": "start", "expect": {"state.n": 0}},
                                       {"message": "no", "expect": {"state.n": 1}}]}]
        r = explore(lambda _: s, seed)
        self.assertEqual(exit_code(r), 1)
        self.assertEqual(s.seen, ["start"])

    def test_stop_on_replay_exception(self):
        f = Mock(side_effect=[Agent(True), RuntimeError("private")])
        r = explore(f, SEEDS, budget=3, rechecks=2)
        self.assertEqual(exit_code(r), 2)
        self.assertEqual(f.call_count, 2)
        self.assertNotIn("private", str(r))

    def test_compare_reply_to_live_count(self):
        cases = [{"id": "counter", "turns": [{"message": "read", "expect": {"reply": {"$number_from": "state.n"}}}]}]
        s = Mock(snapshot=Mock(return_value={"n": 2}), turn=Mock(return_value="12"))
        self.assertEqual(exit_code(explore(lambda _: s, cases)), 1)
        s.snapshot.return_value = {}
        self.assertEqual(exit_code(explore(lambda _: s, cases)), 3)

    def test_preflight_and_bounded_input(self):
        for options in [{"depth": 0}, {"rechecks": 5}, {"budget": 0},
                        {"profile": {"probes": []}},
                        {"profile": {"probes": [{"id": "x", "after": ["y"], "message": "ok", "expect": {"reply": "ok"}}]}},
                        {"profile": {"probes": [{"id": "x", "message": "hi", "values": [1], "expect": {"reply": "ok"}}]}}]:
            with self.assertRaises(ValueError):
                validate_plan(SEEDS, **options)

    def test_cli_and_regression_export(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            opts = ["--adapter", str(ROOT / "examples/desk_agent.py"), "--out", tmp]
            cases = str(ROOT / "examples/desk_cases.json")
            self.assertEqual(main(["explore", *opts, "--cases", cases, "--rechecks", "1",
                                   "--profile", str(ROOT / "examples/desk_probes.json")]), 1)
            out = load_cases(Path(tmp) / "report.json")
            self.assertEqual(out["exploration"]["reproduced"], 1)
            self.assertEqual(len(load_cases(Path(tmp) / "failures.json")), 1)
            self.assertEqual(main(["run", *opts, "--cases", str(Path(tmp) / "failures.json")]), 1)

    def test_escape_route_names(self):
        profile = {"probes": [{"id": "<script>", "message": "go", "expect": {"state.n": 1}}]}
        with TemporaryDirectory() as tmp:
            out = explore(lambda _: Agent(), SEEDS, profile=profile)
            write_report(out, tmp)
            html = (Path(tmp) / "report.html").read_text(encoding="utf8")
            self.assertNotIn("<script>", html)
            self.assertIn("&lt;script&gt;", html)
