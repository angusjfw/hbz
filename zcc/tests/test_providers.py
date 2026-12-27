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
                                   "prompt_eval_count": 30, "prompt_eval_cached_count": 20, "eval_count": 4})
        home = self.ollama(server)
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        [(path, headers, body)] = server.requests
        self.assertEqual((path, body["model"], body["stream"], body["think"]), ("/api/chat", "qwen:7b", False, False))
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertNotIn("authorization", headers)
        [call] = self.calls(home)
        self.assertEqual((call["input"], call["cached"], call["output"]), (30, 20, 4))

    def test_think_can_be_turned_on(self):
        server = self.server(body={"message": {"content": '{"commands": ["git log"]}'}})
        home = self.ollama(server, "think = true")
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        self.assertTrue(server.requests[0][2]["think"])

    def test_native_tool_calls_translate_to_lookups(self):
        replies = iter([
            {"message": {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "read", "arguments": {"path": "package.json"}}},
                {"function": {"name": "grep", "arguments": {"pattern": "metrics", "path": "ops"}}},
            ]}},
            {"message": {"role": "assistant", "content": '{"commands": ["npm run dev"]}'}},
        ])
        class Multi(Server):
            pass
        server = self.server()
        # Swap handler body per request by serving sequentially.
        orig = server.http.RequestHandlerClass.do_POST
        def seq(handler):
            body_in = json.loads(handler.rfile.read(int(handler.headers["Content-Length"])))
            server.requests.append((handler.path, {k.lower(): v for k, v in handler.headers.items()}, body_in))
            data = json.dumps(next(replies)).encode()
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
        server.http.RequestHandlerClass.do_POST = seq
        home = self.ollama(server, "think = true", files={
            "package.json": '{"scripts": {"dev": "vite"}}',
            "ops/cfg.yaml": "metrics_port: 9412\n",
        })
        self.assertEqual(home.suggest("run this app"), ["ok", "npm run dev"])
        self.assertEqual(len(server.requests), 2)
        second_user = server.requests[1][2]["messages"][1]["content"]
        self.assertIn("vite", second_user)
        self.assertIn("metrics_port: 9412", second_user)

    def test_the_cloud_takes_a_key(self):
        server = self.server(body={"message": {"content": '{"commands": ["git log"]}'}})
        home = self.ollama(server, 'key_env = "TEST_KEY"', env={"TEST_KEY": "key-for-tests"})
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        self.assertEqual(server.requests[0][1]["authorization"], "Bearer key-for-tests")

    def test_failures_are_named(self):
        self.assertEqual(self.ollama(self.server(404)).suggest("x"), ["err", "o has no model `qwen:7b`"])
        self.assertEqual(self.ollama(self.server()).suggest("x"), ["err", "o sent something unreadable"])
        home = self.ollama(self.server(), 'key_env = "TEST_KEY"')
        self.assertEqual(home.suggest("x"), ["err", "no o key: set TEST_KEY"])


class OpenAi(ProviderTest):
    def openai(self, server, extra="", **options):
        home = self.home(**options)
        home.config(f'timeout_ms = 1500\n[providers.ds]\nkind = "openai"\nurl = "{server.url}/v1"\n{extra}',
                    model="ds/deepseek-v4.1-flash:1214:cloud")
        return home

    def reply(self, text, usage=None, **more):
        msg = {"role": "assistant", "content": text} | more
        return {"model": "deepseek-v4.1-flash:1214", "choices": [{"message": msg}],
                "usage": usage or {"prompt_tokens": 50, "completion_tokens": 6,
                                   "prompt_tokens_details": {"cached_tokens": 40}}}

    def test_the_request_and_the_reply(self):
        server = self.server(body=self.reply('{"commands": ["git log"]}'))
        home = self.openai(server, 'reasoning_effort = "none"')
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        [(path, headers, body)] = server.requests
        self.assertEqual((path, body["model"], body["reasoning_effort"]),
                         ("/v1/chat/completions", "deepseek-v4.1-flash:1214:cloud", "none"))
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
        self.assertNotIn("authorization", headers)
        [call] = self.calls(home)
        self.assertEqual((call["input"], call["cached"], call["output"], call["replied"]),
                         (50, 40, 6, "deepseek-v4.1-flash:1214"))

    def test_deepseek_cache_hit_field_and_auth(self):
        server = self.server(body=self.reply('{"commands": ["git log"]}',
                                             usage={"prompt_tokens": 60, "completion_tokens": 5, "prompt_cache_hit_tokens": 48}))
        home = self.openai(server, 'key_env = "DS_KEY"', env={"DS_KEY": "secret-key"})
        self.assertEqual(home.suggest("git l"), ["ok", "git log"])
        self.assertEqual(server.requests[0][1]["authorization"], "Bearer secret-key")
        self.assertNotIn("reasoning_effort", server.requests[0][2])
        [call] = self.calls(home)
        self.assertEqual((call["input"], call["cached"], call["output"]), (60, 48, 5))

    def test_failures_are_named(self):
        for status, says in [(401, "ds refused the key"), (404, "ds has no model `deepseek-v4.1-flash:1214:cloud`"),
                             (429, "ds says you are over a limit"), (500, "ds is having trouble")]:
            with self.subTest(status=status):
                kind, text = self.openai(self.server(status)).suggest("x")
                self.assertEqual(kind, "err")
                self.assertIn(says, text)
        self.assertEqual(self.openai(self.server()).suggest("x"), ["err", "ds sent something unreadable"])
        self.assertEqual(self.openai(self.server(body=self.reply(None, refusal="no"))).suggest("x"),
                         ["err", "the model declined to answer"])
        home = self.openai(self.server(), 'key_env = "DS_KEY"', env={"DS_KEY": ""})
        self.assertEqual(home.suggest("x"), ["err", "no ds key: set DS_KEY"])

    def test_no_reply_in_time_and_nothing_listening(self):
        home = self.openai(self.server(body=self.reply("{}"), delay=4))
        self.assertEqual(home.suggest("x"), ["err", "no reply from ds/deepseek-v4.1-flash:1214:cloud in 2s"])
        server = self.server()
        home = self.openai(server)
        server.http.server_close()
        self.assertEqual(home.suggest("x"), ["err", "can't reach ds"])

    def test_openai_tool_calls_with_json_string_arguments(self):
        replies = iter([
            self.reply("", tool_calls=[{"id": "c1", "type": "function",
                                        "function": {"name": "read", "arguments": '{"path": "a.txt", "start": 2, "end": 3}'}}]),
            self.reply('{"commands": ["echo two"]}'),
        ])
        server = self.server()
        def seq(handler):
            body_in = json.loads(handler.rfile.read(int(handler.headers["Content-Length"])))
            server.requests.append((handler.path, {k.lower(): v for k, v in handler.headers.items()}, body_in))
            data = json.dumps(next(replies)).encode()
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
        server.http.RequestHandlerClass.do_POST = seq
        home = self.openai(server, files={"a.txt": "one\ntwo\nthree\nfour\n"})
        self.assertEqual(home.suggest("read it"), ["ok", "echo two"])
        self.assertIn("2: two\n3: three", server.requests[1][2]["messages"][1]["content"])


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


class Cost(ProviderTest):
    def totals(self, home):
        [(day, models)] = json.loads(home.zcc("cost", "--json").stdout).items()
        self.assertRegex(day, r"^\d{4}-\d\d-\d\d$")
        return models

    def claude(self, record="", mode="", timeout=1500):
        home = self.home()
        (home.home / "claude-mode").write_text(mode)
        home.config(f'timeout_ms = {timeout}\n[providers.c]\nkind = "claude"\nprogram = "{HERE / "fake-claude"}"\n',
                    model="c/haiku", record=record)
        return home

    def test_requests_add_up(self):
        home = self.claude()
        self.assertEqual(home.zcc("cost").stdout, "nothing used yet\n")
        for line in ("1-1-1", "1-1-2"):
            self.assertEqual(home.suggest("git SECRET-LINE", line), ["ok", "git log"])
        self.assertEqual(self.totals(home), {"c/haiku": {
            "requests": 2, "replies": 2, "priced": 2, "input": 830, "cached": 800, "output": 14, "usd": 0.005}})
        self.assertIn("$0.0050", home.zcc("cost").stdout)
        self.assertNotIn("SECRET-LINE", (home.state / "cost.json").read_text())

    def test_lines_that_are_not_recorded_still_count(self):
        home = self.claude()
        home.zcc("recording", "off")
        home.suggest("git l")
        home.finish("git log")
        self.assertFalse((home.state / "log.jsonl").exists())
        self.assertEqual(self.totals(home)["c/haiku"]["replies"], 1)

    def test_a_request_without_a_reply_is_counted_apart(self):
        home = self.claude(mode="hang", timeout=300)
        self.assertEqual(home.suggest("git l")[0], "err")
        total = self.totals(home)["c/haiku"]
        self.assertEqual((total["requests"], total["replies"], total["usd"]), (1, 0, 0))
        self.assertIn("1 request that was stopped or failed", home.zcc("cost").stdout)

    def test_a_provider_without_prices(self):
        home = self.home()
        server = self.server(body=message('{"commands": ["git log"]}'))
        home.env["TEST_KEY"] = "k"
        home.config(f'[providers.api]\nkind = "anthropic"\nurl = "{server.url}"\nkey_env = "TEST_KEY"\n', model="api/m")
        home.suggest("git l")
        total = self.totals(home)["api/m"]
        self.assertEqual((total["input"], total["output"], total["priced"]), (415, 7, 0))
        self.assertIn("1 reply from models that don't report one", home.zcc("cost").stdout)
        self.assertNotIn("$", home.zcc("cost").stdout)

    def test_it_can_be_turned_off(self):
        home = self.claude(record="cost = false")
        home.suggest("git l")
        self.assertFalse((home.state / "cost.json").exists())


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
