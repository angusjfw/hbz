"""What each provider is sent, and what is made of its replies and failures.

The Claude API and Ollama are a server in this process; `claude` is fake-claude.
"""

import json
import os
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from harness import BIN, HERE, BinaryTest


class Server:
    """Answers every POST with `status` and `body`, and keeps what it was sent."""

    def __init__(self, status=200, body=None, delay=0):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body_in = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body_in))
                time.sleep(delay)
                data = json.dumps(body or {}).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except BrokenPipeError:
                    pass

            def log_message(self, *_):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


def message(text, **more):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "m", "stop_reason": "end_turn",
            "stop_sequence": None, "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": 10, "output_tokens": 7, "cache_read_input_tokens": 400,
                      "cache_creation_input_tokens": 5}} | more


class ProviderTest(BinaryTest):
    def server(self, *args, **options):
        server = Server(*args, **options)
        self.addCleanup(server.close)
        return server

    def calls(self, home):
        """The model calls logged for the line."""
        home.finish("git log")
        return json.loads((home.state / "log.jsonl").read_text().splitlines()[-1])["calls"]


class ClaudeApi(ProviderTest):
    def api(self, server, extra="", key="key-for-tests", **options):
        home = self.home(env={"TEST_KEY": key}, **options)
        home.config(f'timeout_ms = 1500\n[providers.api]\nkind = "anthropic"\nurl = "{server.url}"\n'
                    f'key_env = "TEST_KEY"\n{extra}', model="api/claude-haiku-5-5")
        return home

    def test_the_request_and_the_reply(self):
        server = self.server(body=message('{"commands": ["git log"]}'))
        home = self.api(server)
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        [(path, headers, body)] = server.requests
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["authorization"], "Bearer key-for-tests")
        self.assertEqual(body["model"], "claude-haiku-5-5")
        self.assertEqual(body["output_config"], {"effort": "low"})
        self.assertEqual(body["system"][0]["cache_control"]["type"], "ephemeral")
        self.assertIn("You suggest zsh commands", body["system"][0]["text"])
        self.assertIn("git l", json.dumps(body["messages"]))
        [call] = self.calls(home)
        self.assertEqual((call["input"], call["cached"], call["output"]), (415, 400, 7))

    def test_the_context_is_the_same_for_every_request_on_a_line(self):
        server = self.server(body=message('{"commands": ["git log"]}'))
        home = self.api(server)
        home.suggest("git l")
        (home.work / "new-file").write_text("")
        home.suggest("git lo")
        first, second = (r[2]["system"] for r in server.requests)
        self.assertEqual(first, second)

    def test_failures_are_named(self):
        error = {"type": "error", "error": {"type": "x", "message": "MODEL SAID THIS"}}
        for status, says in [(401, "refused the key in TEST_KEY"), (404, "doesn't have that model"),
                             (429, "over a limit"), (400, "rejected the request (HTTP 400)"), (529, "having trouble")]:
            with self.subTest(status=status):
                home = self.api(self.server(status, error))
                kind, text = home.suggest("git l")
                self.assertEqual(kind, "err")
                self.assertIn(says, text)
                self.assertNotIn("MODEL SAID", text)

    def test_no_reply_in_time(self):
        home = self.api(self.server(body=message("{}"), delay=4))
        start = time.time()
        kind, text = home.suggest("git l")
        self.assertEqual(kind, "err")
        self.assertRegex(text, "too long|no reply")
        self.assertLess(time.time() - start, 3)

    def test_nothing_listening(self):
        server = self.server()
        home = self.api(server)
        server.http.server_close()
        self.assertEqual(home.suggest("git l"), ["err", "can't reach the Claude API"])

    def test_a_refusal(self):
        home = self.api(self.server(body=message("", stop_reason="refusal", content=[])))
        self.assertEqual(home.suggest("git l"), ["err", "the model declined to answer"])

    def test_no_key(self):
        server = self.server()
        home = self.api(server, key="")
        kind, text = home.suggest("git l")
        self.assertEqual(kind, "err")
        self.assertIn("set TEST_KEY", text)
        # Nor is another key used in its place.
        home.env["ANTHROPIC_API_KEY"] = "someone-elses"
        self.assertEqual(home.suggest("git l")[0], "err")
        self.assertEqual(server.requests, [])


class Ollama(ProviderTest):
    def ollama(self, server, extra="", **options):
        home = self.home(**options)
        home.config(f'[providers.o]\nkind = "ollama"\nurl = "{server.url}"\n{extra}', model="o/qwen:7b")
        return home

    def test_the_request_and_the_reply(self):
        server = self.server(body={"message": {"role": "assistant", "content": '{"commands": ["git log"]}'},
                                   "prompt_eval_count": 30, "eval_count": 4})
        home = self.ollama(server)
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        [(path, headers, body)] = server.requests
        self.assertEqual((path, body["model"], body["stream"]), ("/api/chat", "qwen:7b", False))
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertNotIn("authorization", headers)
        [call] = self.calls(home)
        self.assertEqual((call["input"], call["output"]), (30, 4))

    def test_the_cloud_takes_a_key(self):
        server = self.server(body={"message": {"content": '{"commands": ["git log"]}'}})
        home = self.ollama(server, 'key_env = "TEST_KEY"', env={"TEST_KEY": "key-for-tests"})
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        self.assertEqual(server.requests[0][1]["authorization"], "Bearer key-for-tests")

    def test_failures_are_named(self):
        self.assertEqual(self.ollama(self.server(404)).suggest("x"), ["err", "Ollama has no model `qwen:7b`"])
        self.assertEqual(self.ollama(self.server()).suggest("x"), ["err", "Ollama sent something unreadable"])
        home = self.ollama(self.server(), 'key_env = "TEST_KEY"')
        self.assertEqual(home.suggest("x"), ["err", "no Ollama key: set TEST_KEY"])


def alive(pid):
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


class ClaudeProgram(ProviderTest):
    def claude(self, mode="", timeout=5000, **options):
        home = self.home(env={"ANTHROPIC_API_KEY": "sk-not-for-claude", "CLAUDECODE": "1"} | options.pop("env", {}), **options)
        home.config(f'timeout_ms = {timeout}\n[providers.c]\nkind = "claude"\nprogram = "{HERE / "fake-claude"}"\n',
                    model="c/claude-haiku-5-5")
        (home.home / "claude-mode").write_text(mode)
        return home

    def seen(self, home):
        return json.loads((home.home / "claude-seen.json").read_text())

    def gone(self, pids):
        end = time.time() + 3
        while time.time() < end and any(map(alive, pids)):
            time.sleep(0.02)
        self.assertEqual([p for p in pids if alive(p)], [])

    def test_how_it_is_called(self):
        home = self.claude(files={"only-in-context.txt": ""})
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        seen = self.seen(home)
        self.assertIn("only-in-context.txt", seen["system"])
        self.assertIn("git l", seen["message"]["message"]["content"][0]["text"])
        args = " ".join(seen["args"])
        self.assertNotIn("only-in-context", args)
        self.assertNotIn("git l", args)
        self.assertEqual(seen["args"][seen["args"].index("--tools") + 1], "")
        self.assertEqual(seen["args"][seen["args"].index("--setting-sources") + 1], "")
        self.assertIn("--no-session-persistence", seen["args"])
        self.assertNotIn("ANTHROPIC_API_KEY", seen["env"])
        self.assertNotIn("CLAUDECODE", seen["env"])
        self.assertEqual(seen["cwd"], str(home.state))
        self.assertTrue(seen["leads_session"])
        [call] = self.calls(home)
        self.assertEqual((call["input"], call["cached"], call["output"]), (415, 400, 7))

    def test_a_prompt_bigger_than_a_pipe(self):
        home = self.claude(files={f"{'long-name-' * 20}{i}": "" for i in range(80)})
        recent = [f"0\techo {'word ' * 2000}{i}" for i in range(20)]
        self.assertEqual(home.suggest("git l", recent=recent), ["ok", "git log"])
        self.assertGreater(len(self.seen(home)["system"]), 20_000)

    def test_it_and_what_it_started_are_gone_after_the_reply(self):
        home = self.claude()
        home.suggest("git l")
        self.gone(self.seen(home)["pids"])

    def test_it_goes_when_the_request_is_dropped(self):
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(sig=sig):
                home = self.claude("hang")
                home.zcc("begin", "--line", "1-1-1", "--cwd", str(home.work))
                fields = {"line": "1-1-1", "cwd": home.work, "buffer": "git l", "delay": 0}
                p = subprocess.Popen([str(BIN), "suggest"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=home.env)
                p.stdin.write("".join(f"{k}={v}\0" for k, v in fields.items()).encode())
                p.stdin.close()
                seen = home.home / "claude-seen.json"
                end = time.time() + 5
                while not seen.exists() and time.time() < end:
                    time.sleep(0.02)
                os.kill(p.pid, sig)
                self.assertEqual(p.stdout.read(), b"")
                p.stdout.close()
                p.wait(3)
                self.gone(self.seen(home)["pids"])

    def test_it_goes_when_it_takes_too_long(self):
        home = self.claude("hang", timeout=700)
        self.assertEqual(home.suggest("git l"), ["err", "no reply from c/claude-haiku-5-5 in 1s"])
        self.gone(self.seen(home)["pids"])

    def test_failures_are_named(self):
        for mode, says in [("status 401", "isn't logged in"), ("status 429", "over a limit"),
                           ("status 529", "having trouble"), ("die", "stopped without replying")]:
            with self.subTest(mode=mode):
                home = self.claude(mode)
                kind, text = home.suggest("secret-plan")
                self.assertEqual(kind, "err")
                self.assertIn(says, text)
                self.assertNotIn("secret-plan", text)

    def test_not_installed(self):
        home = self.home()
        home.config('[providers.c]\nkind = "claude"\nprogram = "no-such-program"\n', model="c/m")
        self.assertEqual(home.suggest("x"), ["err", "`no-such-program` isn't installed"])


class Config(BinaryTest):
    def test_mistakes_are_shown_on_the_line(self):
        home = self.home()
        home.suggest("x")
        path = home.home / ".config/zcc/config.toml"
        for text, says in [("delay = 3", "unknown field `delay`"), ("[models]\nsuggest = 'x'", "should be `provider/model`"),
                           ("[models]\nsuggest = 'x/y'", "no provider `x`")]:
            with self.subTest(text=text):
                path.write_text(text)
                kind, message = home.suggest("x")
                self.assertEqual(kind, "err")
                self.assertIn(says, message)
