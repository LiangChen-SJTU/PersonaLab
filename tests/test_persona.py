"""Offline checks, including concurrency, endpoint validation and partial failures."""

import copy
from http.client import HTTPConnection
import json
import threading
import unittest
from unittest.mock import patch

from evaluate import read, audit
from persona import api, engine
from persona.portraits import materials, validate
from run import Studio, server


class Simulation(unittest.TestCase):
    def setUp(self):
        self.sample = read("old_street.json")
        self.people = self.sample["people"]
        self.client = api.Api("127.0.0.1", "/v1/chat/completions", "test", "", 8080)

    def test_replay(self):
        self.assertEqual(audit(self.people, self.sample["turns"]), 9)
        self.sample["turns"][1]["answers"][0]["speech"] += "!"
        with self.assertRaises(ValueError):
            audit(self.people, self.sample["turns"])

    def test_validation(self):
        validate({"people": self.people, "text": "一个新问题"})
        for value in (101, -1, True, 1.5):
            self.people[0]["weights"][0] = value
            with self.assertRaises(ValueError):
                validate({"people": self.people, "text": "一个新问题"})

    def test_empty_memories(self):
        self.people[0]["memories"] = []
        data = materials(self.people[0], [], "现在呢？")
        self.assertEqual(data["人物"]["lin"]["过往经历"], [])

    def test_independent_requests_keep_exact_speech(self):
        barrier = threading.Barrier(3, timeout=4)
        history = copy.deepcopy(self.sample["turns"][:1])
        for p in self.people:
            p["name"] = "同名人物"

        def reply(client, ip, messages, deadline):
            data = json.loads(messages[1]["content"])
            (key,) = data["人物"]
            person = next(p for p in self.people if p["id"] == key)
            self.assertEqual(data, materials(person, history, "你呢？"))
            self.assertEqual(
                data["此前对话"][0]["本人的原话"], history[0]["reply"][key]["speech"]
            )
            barrier.wait()
            return {"speech": "  " + key + "\n"}, 12, 7

        with patch.object(api, "complete", side_effect=reply):
            result = engine.simulate(self.client, self.people, history, "你呢？")
        self.assertEqual(
            [a["speech"] for a in result["answers"]], ["  lin\n", "  chen\n", "  su\n"]
        )
        self.assertEqual(len(history), 1)
        self.assertEqual(result["usage"]["input"], 36)

    def test_atomic_history(self):
        studio = Studio(self.client)
        args = dict(people=self.people, text="怎么选？", prev="", consent=True)
        with patch.object(
            api, "complete", return_value=({"speech": "愿意"}, None, None)
        ):
            first = studio.execute("/api/turn", args, None)
        self.assertTrue(first["turns"][0]["usage"]["unreported"])
        args["prev"] = first["receipt"]

        def fail(client, ip, messages, deadline):
            if "chen" in json.loads(messages[1]["content"])["人物"]:
                raise api.Unavailable("timeout")
            return {"speech": "原文"}, 7, 2

        with patch.object(api, "complete", side_effect=fail):
            with self.assertRaises(api.Unavailable):
                studio.execute("/api/turn", args, None)
        self.assertEqual(len(studio.history), 1)
        self.assertEqual(len(first["turns"]), 1)
        self.people[0]["bio"] = "新画像"
        with self.assertRaises(ValueError):
            studio.execute("/api/turn", args, None)

    def test_untrusted_endpoint(self):
        for base in (
            "https://127.0.0.1",
            "http://example.org/v1",
            "https://[::1]",
            "https://example.org:8080",
            "https://example.org/v1?x=1",
            "https://10.0.1.1",
        ):
            with self.assertRaises(api.Unavailable):
                api.parse({"base": base, "model": "example"}, "demo-only")
        with patch(
            "socket.getaddrinfo",
            return_value=[
                (api.socket.AF_INET, 1, 6, "", ("8.8.8.8", 443)),
                (api.socket.AF_INET, 1, 6, "", ("192.168.0.1", 443)),
            ],
        ):
            with self.assertRaises(api.Unavailable):
                api.resolve("example.org")

    def test_protocol(self):
        client = api.parse(
            {"base": "https://example.org/v1", "model": "x/v2"}, "demo-only"
        )
        self.assertEqual(client.path, "/v1/chat/completions")
        for content in (
            "{}",
            '{"speech":""}',
            '{"speech":"demo-only"}',
            '{"speech":"ok","score":4}',
            '{"speech":"甲","speech":"乙"}',
        ):
            with patch.object(
                api,
                "request",
                return_value={"choices": [{"message": {"content": content}}]},
            ):
                with self.assertRaises(api.Unavailable):
                    api.complete(client, "8.8.8.8", [], 1000)

    def test_http_boundary(self):
        with server(0, self.client) as httpd:
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:

                def call(method, path, headers=None):
                    con = HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
                    try:
                        con.request(method, path, b"{}", headers or {})
                        r = con.getresponse()
                        return r.status, r.read()
                    finally:
                        con.close()

                self.assertEqual(call("GET", "/config.local.json")[0], 404)
                self.assertEqual(
                    call("GET", "/api/config", {"Host": "untrusted.example"})[0], 403
                )
                self.assertNotIn(b"api_key", call("GET", "/api/config")[1])
                self.assertEqual(
                    call(
                        "POST",
                        "/api/test",
                        {
                            "Origin": "https://example.org",
                            "Content-Type": "application/json",
                            "X-PersonaLab": "1",
                        },
                    )[0],
                    403,
                )
            finally:
                httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
