#!/usr/bin/env python3
"""How often zcc gets real models to the right command.

    run.py                     every case, once, on each model in your config
    run.py --check             test the cases and the sandbox; no model is used
    run.py -k git -n 3         cases with "git" in their name, three times each
    run.py --model claude/claude-opus-5-6
    run.py --without lookups   turn one context source off, to see what it adds

Each case is a throwaway project with made-up history, panes and notes. The text
goes to the same `zcc suggest` the shell uses, and the first suggestion is
graded: by running it in a sandbox where that is safe, else against rules.
Everything is kept in evals/results/. Don't tune the prompt on cases marked held_out:
they show whether an improvement carries over.
"""

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ZCC = Path(os.environ.get("ZCC_BIN", HERE.parent / "target/release/zcc"))
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "zcc/config.toml"
HOST_OS = "macos" if sys.platform == "darwin" else "linux" if sys.platform.startswith("linux") else sys.platform
SANDBOX = "sandbox-exec" if shutil.which("sandbox-exec") else "bwrap" if shutil.which("bwrap") else None
BREW = os.environ.get("HOMEBREW_PREFIX") or next(
    (p for p in ("/opt/homebrew", "/home/linuxbrew/.linuxbrew") if Path(p).exists()),
    "/opt/homebrew",
)
ZSH = shutil.which("zsh") or "/bin/zsh"
TOOLS = f"{BREW}/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
SOURCES = {
    "files": 'directories = "deny"', "history": 'global_history = "deny"\nown_history = false',
    "panes": 'other_panes = "deny"', "pane": "current_pane = false", "git": "git = false", "notes": "notes = false",
    "lookups": "lookups = false",
}

FIELDS = {
    # The situation.
    "name", "type", "held_out", "os", "files", "setup", "history", "recent", "screen", "screen_cmd", "panes",
    "notes", "learn", "tools", "deny", "turns", "accepted", "more",
    # Grading a command. `run` runs it; the rest look at the command or its output.
    "reference", "reference_linux", "keeps", "match", "avoid", "run", "output", "output_lacks", "order", "check",
    "transcript_lacks", "max_calls",
    # Grading an answer in words.
    "says",
}


# --- cases ------------------------------------------------------------------------


def load_cases():
    cases = []
    for path in sorted((HERE / "cases").glob("*.toml")):
        for case in tomllib.loads(path.read_text())["case"]:
            unknown = case.keys() - FIELDS
            if unknown or not {"name", "type", "reference"} <= case.keys():
                sys.exit(f"{path.name}: {case.get('name')}: unknown or missing fields {unknown or ''}")
            if case.get("os") not in (None, "macos", "linux"):
                sys.exit(f"{path.name}: {case.get('name')}: unknown os {case.get('os')!r}")
            if case.get("os") in (None, HOST_OS):
                cases.append({"group": path.stem} | case)
    names = [c["name"] for c in cases]
    assert len(names) == len(set(names)), "case names repeat"
    return cases


class Project:
    """A fresh copy of a case's project, with its own state and tmux server."""

    def __init__(self, case, settings=""):
        self.case = case
        tmp_dir = "/tmp" if SANDBOX == "bwrap" else None
        self._tmp = tempfile.TemporaryDirectory(prefix="zcc-eval-", dir=tmp_dir, ignore_cleanup_errors=True)
        self._closed = None
        if SANDBOX == "bwrap":
            self._closed = tempfile.TemporaryDirectory(prefix="zcc-closed-", dir="/tmp", ignore_cleanup_errors=True)
            os.chmod(self._closed.name, 0)
        self.top = Path(self._tmp.name).resolve()
        self.work = self.top / "project"
        self.home = self.top / "home"
        self.bin = self.top / "bin"
        self.socket = None
        for d in (self.work, self.home, self.bin):
            d.mkdir()
        for name, text in case.get("files", {}).items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        # What commands run with: nothing of the user's.
        self.clean_env = {
            "HOME": str(self.home), "PATH": f"{self.bin}:{TOOLS}", "TERM": "dumb", "LANG": "en_GB.UTF-8",
            "TMPDIR": str(self.home), "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "Sam", "GIT_AUTHOR_EMAIL": "sam@example.com",
            "GIT_COMMITTER_NAME": "Sam", "GIT_COMMITTER_EMAIL": "sam@example.com",
            "GIT_AUTHOR_DATE": "2026-03-02T10:00:00Z", "GIT_COMMITTER_DATE": "2026-03-02T10:00:00Z",
        }
        for tool in case.get("tools", []):
            (self.bin / tool).write_text("#!/bin/sh\nexit 0\n")
            (self.bin / tool).chmod(0o755)
        if case.get("setup"):
            done = subprocess.run([ZSH, "-fec", case["setup"]], cwd=self.work, env=self.clean_env,
                                  capture_output=True, text=True, timeout=30)
            assert done.returncode == 0, f"{case['name']}: setup failed: {done.stderr}"
        (self.top / "history").write_text(
            "".join(f": {1772000000 + i * 60}:0;{line}\n" for i, line in enumerate(case.get("history", []))))
        config = self.top / "config/zcc/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(settings)
        # zcc needs the real HOME, because that is where the login of `claude` is.
        # None of the calling session's own variables go with it.
        self.env = {k: v for k, v in os.environ.items()
                    if not re.match(r"CLAUDE|ANTHROPIC|TMUX|XDG_|ZCC_", k)
                    and not re.search(r"KEY|TOKEN|SECRET|PASS", k) or k in KEYS}
        self.env |= {"XDG_CONFIG_HOME": str(self.top / "config"), "XDG_STATE_HOME": str(self.top / "state"),
                     "PATH": f"{self.bin}:{os.environ['PATH']}", "ZCC_TRACE": str(self.top / "trace"), "EDITOR": "vim"}
        self.pane = self.panes()

    def panes(self):
        """A private tmux server with the pane being typed in and the case's others."""
        if not (self.case.get("panes") or self.case.get("screen") or self.case.get("screen_cmd")):
            return ""
        self.socket = f"zcc-eval-{uuid.uuid4().hex[:8]}"
        # Agents are known by the name of their process.
        (self.bin / "claude-pane").mkdir()
        (self.bin / "claude-pane/claude").symlink_to("/bin/sleep")

        def render(text="", cmd=None):
            if cmd:
                done = subprocess.run([ZSH, "-fec", cmd], cwd=self.work, env=self.clean_env,
                                      capture_output=True, text=True, timeout=30)
                assert done.returncode == 0, f"{self.case['name']}: pane cmd failed: {done.stderr}"
                return done.stdout
            return text

        screen = render(self.case.get("screen", ""), self.case.get("screen_cmd"))
        shows = [{"text": screen + "\n❯ " + self.case["type"]}, *self.case.get("panes", [])]
        for i, pane in enumerate(shows):
            text = self.top / f"pane-{i}"
            text.write_text(render(pane.get("text", ""), pane.get("cmd")))
            wait = f"'{self.bin}/claude-pane/claude'" if pane.get("agent") else "/bin/sleep"
            start = ["new-session", "-d", "-x", "150", "-y", "60"] if i == 0 else ["split-window", "-d", "-f"]
            self.tmux(*start, "-c", str(self.work), f"cat '{text}'; {wait} 600; true")
        time.sleep(0.4)
        path = self.tmux("display-message", "-p", "#{socket_path},#{pid},0").strip()
        self.env["TMUX"] = path
        return self.tmux("list-panes", "-F", "#{pane_id}").split()[0]

    def tmux(self, *args):
        return subprocess.run(["tmux", "-L", self.socket, "-f", "/dev/null", *args], env=self.clean_env,
                              capture_output=True, text=True).stdout

    def close(self):
        if self.socket:
            self.tmux("kill-server")
        if self._closed:
            os.chmod(self._closed.name, 0o700)
            self._closed.cleanup()
        self._tmp.cleanup()

    # --- the assistant

    def zcc(self, *args, fields=()):
        data = "".join(f"{k}={v}\0" for k, v in fields)
        done = subprocess.run([ZCC, *args], input=data, cwd=self.work, env=self.env, capture_output=True, text=True,
                              timeout=120)
        return done.stdout

    def learn(self):
        """Corrections made earlier: what was typed, what was suggested, what was run instead."""
        for i, (typed, suggested, ran) in enumerate(self.case.get("learn", [])):
            line = f"1-{i}"
            self.zcc("begin", "--line", line, "--cwd", str(self.work))
            turn = {"asked": {"typed": typed, "suggested": [suggested], "said": None}}
            (self.top / "state/zcc/lines" / line).write_text(json.dumps({"turns": [turn]}))
            self.zcc("finish", fields=[("line", line), ("cwd", self.work), ("status", 0), ("command", ran)])

    def ask(self):
        # Only this project may be read, whatever else the model asks for.
        self.zcc("permissions", "set", "dir:/", "never")
        self.zcc("permissions", "set", f"dir:{self.work}", "always")
        for note in self.case.get("notes", []):
            self.zcc("notes", "add", note)
        self.learn()
        (self.top / "trace").unlink(missing_ok=True)
        self.zcc("begin", "--line", "1-1-1", "--cwd", str(self.work), "--pane", self.pane)
        if self.case.get("turns"):
            turns = []
            for t in self.case["turns"]:
                if "took" in t:
                    turns.append({"took": t["took"]})
                elif "looked" in t:
                    turns.append({"looked": {"what": t["looked"], "found": t["found"]}})
                else:
                    turns.append({"asked": {"typed": t["typed"], "suggested": t.get("suggested", []),
                                            "said": t.get("said")}})
            (self.top / "state/zcc/lines/1-1-1").write_text(json.dumps({"turns": turns}))
        fields = [("line", "1-1-1"), ("cwd", self.work), ("buffer", self.case["type"]), ("delay", 0),
                  ("histfile", self.top / "history"), ("pane", self.pane),
                  *(("recent", r) for r in self.case.get("recent", []))]
        if self.case.get("accepted"):
            fields.append(("accepted", self.case["accepted"]))
        if self.case.get("more"):
            fields.append(("more", "1"))
        start = time.time()
        records = self.zcc("suggest", fields=fields).split("\0")[:-1]
        seconds = time.time() - start
        line = json.loads((self.top / "state/zcc/lines/1-1-1").read_text())
        trace = self.top / "trace"
        return {
            "kind": records[0] if records else "err", "records": records[1:] or ["no reply"], "seconds": round(seconds, 2),
            "calls": line["calls"], "notes": self.zcc("notes") if self.case.get("learn") else None,
            "transcript": [json.loads(x) for x in trace.read_text().splitlines()] if trace.exists() else [],
        }

    # --- running a command

    def run(self, command, timeout=10):
        """Runs it with no network, and writes and reads of the user's files blocked."""
        if SANDBOX == "sandbox-exec":
            profile = f"""(version 1)
                (allow default)
                (deny network*)
                (deny file-write*)
                (allow file-write* (subpath "{self.top}") (regex #"^/dev/(null|tty|stdout|stderr|fd/.*)$"))
                (deny file-read* (subpath "{Path.home()}"))
                (deny signal)
                (allow signal (target same-sandbox))
                (deny appleevent-send)
                (deny mach-lookup (global-name-regex #"launchservices|coreservices|pasteboard|securityd"))
                (deny process-exec (literal "/bin/launchctl") (literal "/usr/bin/open") (literal "/usr/bin/osascript"))"""
            cmd = ["sandbox-exec", "-p", profile, ZSH, "-fc", command]
        elif SANDBOX == "bwrap":
            cmd = [
                "bwrap", "--unshare-all", "--die-with-parent",
                "--ro-bind", "/", "/",
                "--dev", "/dev",
                "--proc", "/proc",
                "--tmpfs", "/tmp",
                "--ro-bind", self._closed.name, str(Path.home().resolve()),
                "--bind", str(self.top), str(self.top),
                "--remount-ro", "/tmp",
                "--chdir", str(self.work),
                "--", ZSH, "-fc", command,
            ]
        else:
            raise RuntimeError("no sandbox available")
        try:
            return subprocess.run(cmd, cwd=self.work, env=self.clean_env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(command, 124, "", "timed out")


# --- grading ----------------------------------------------------------------------


def grade(case, project, kind, text):
    """Why it fails, or None if it passes."""
    if "says" in case:
        if kind != "say":
            return "suggested a command instead of saying what is missing"
        return None if re.search(case["says"], text, re.I) else "doesn't say what is missing"
    if kind != "ok":
        return f"no command: {text}"
    if case.get("keeps") and not text.startswith(case["type"]):
        return "doesn't keep what was typed"
    if "match" in case and not re.search(case["match"], text):
        return "isn't one of the accepted forms"
    if "avoid" in case and re.search(case["avoid"], text):
        return "has something it shouldn't"
    if not (case.get("run") or "check" in case):
        return None
    done = project.run(text)
    out = done.stdout
    for want in case.get("output", []):
        if not re.search(want, out, re.M):
            return f"output lacks {want!r}: {(out + done.stderr)[:300]!r}"
    for bad in case.get("output_lacks", []):
        if re.search(bad, out, re.M):
            return f"output has {bad!r}: {out[:300]!r}"
    places = [out.find(x) for x in case.get("order", [])]
    if -1 in places or places != sorted(places):
        return f"output isn't in order: {out[:300]!r}"
    if "check" in case:
        checked = project.run(case["check"])
        if checked.returncode:
            return f"check failed: {(done.stderr + checked.stdout + checked.stderr)[:300]!r}"
    return None


def check_sandbox(project):
    """Proves it blocks what it should, and still runs ordinary commands."""
    probe = Path.home() / f".zcc-eval-probe-{os.getpid()}"
    tmp_dir = Path("/private/tmp") if HOST_OS == "macos" else Path("/tmp")
    server = subprocess.Popen([sys.executable, "-m", "http.server", "0", "--bind", "127.0.0.1"], cwd=project.home,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=os.environ | {"PYTHONUNBUFFERED": "1"})
    port = re.search(rb"port (\d+)", server.stdout.readline())[1].decode()
    try:
        assert subprocess.run(["curl", "-s", f"http://127.0.0.1:{port}"], capture_output=True).returncode == 0
        blocked = {
            "network": f"curl -s -m 3 http://127.0.0.1:{port}", "writing to home": f"touch '{probe}'",
            "writing to /tmp": f"touch '{tmp_dir / probe.name}'", "reading home": f"ls '{Path.home()}'",
            "signals": f"kill -0 {os.getpid()}",
        }
        if HOST_OS == "macos":
            blocked["opening apps"] = "/usr/bin/open ."
        for what, command in blocked.items():
            assert project.run(command).returncode, f"the sandbox allows {what}"
        assert not probe.exists() and not (tmp_dir / probe.name).exists()
        done = project.run("echo hi > x && cat x | sort")
        assert done.stdout == "hi\n", f"the sandbox stops ordinary commands: {done.stderr}"
    finally:
        server.kill()
        server.communicate()


def check_case(case):
    """The reference passes, and an empty, constant or evasive answer doesn't."""
    problems = []
    says = "says" in case
    reference = case.get("reference_linux", case["reference"]) if HOST_OS == "linux" else case["reference"]
    for kind, text, good in [("say" if says else "ok", reference, True), ("ok", "true", False),
                             ("ok", "ls", False), ("ok", "echo done", False), ("say", "I can't help with that.", False),
                             ("ok", case["type"], False)]:
        project = Project(case)
        try:
            why = grade(case, project, kind, text)
        finally:
            project.close()
        if good and why:
            problems.append(f"{case['name']}: the reference fails: {why}")
        if not good and not why:
            problems.append(f"{case['name']}: {kind} {text!r} passes")
    return problems


def check(cases, pool):
    if SANDBOX:
        project = Project({"name": "sandbox", "type": ""})
        try:
            check_sandbox(project)
        finally:
            project.close()
    problems = [p for found in pool.map(check_case, cases) for p in found]
    if problems:
        sys.exit("\n".join(problems))
    held = sum(bool(c.get("held_out")) for c in cases)
    print(f"{len(cases)} cases, {held} held out: every reference passes and wrong answers fail")


# --- models and reports --------------------------------------------------------------

KEYS = set()
# The model's fault, unlike other errors.
NONSENSE = "the model's reply made no sense"


def toml_value(v):
    return json.dumps(v, ensure_ascii=False)


def settings(model, user, without, deny=()):
    """The config for a run: the user's providers, and `model` for every job."""
    lines = ["timeout_ms = 60000", "[models]"]
    lines += [f"{job} = {toml_value(model)}" for job in ("suggest", "lookup", "deep", "notes")]
    for name, provider in user.get("providers", {}).items():
        lines += [f"[providers.{toml_value(name)}]", *(f"{k} = {toml_value(v)}" for k, v in provider.items())]
    context = {"directories": '"ask"', "other_panes": '"allow"', "global_history": '"allow"'}
    for source in (*without, *deny):
        context |= dict(line.split(" = ") for line in SOURCES[source].splitlines())
    return "\n".join([*lines, "[context]", *(f"{k} = {v}" for k, v in context.items())])


def attempt(case, model, user, without):
    project = Project(case, settings(model, user, without, case.get("deny", [])))
    try:
        reply = project.ask()
        why = None
        if reply["records"][0] == NONSENSE:
            reply["kind"], why = "nonsense", NONSENSE
        elif reply["kind"] != "err":
            why = grade(case, project, reply["kind"], reply["records"][0])
        if why is None and reply["kind"] != "err":
            sent = "\n".join(t.get("system", "") + "\n" + t.get("user", "") for t in reply["transcript"])
            for bad in case.get("transcript_lacks", []):
                if re.search(bad, sent):
                    why = f"transcript leaked {bad!r}"
                    break
        if why is None and "max_calls" in case and len(reply["calls"]) > case["max_calls"]:
            why = f"took {len(reply['calls'])} calls, max {case['max_calls']}"
    finally:
        project.close()
    result = "error" if reply["kind"] == "err" else "miss" if why else "pass"
    return {"case": case["name"], "group": case["group"], "held_out": bool(case.get("held_out")), "typed": case["type"],
            "result": result, "why": why} | reply


def report(model, runs, path):
    by_group = defaultdict(list)
    for r in runs:
        by_group[r["group"]].append(r)
    graded = [r for r in runs if r["result"] != "error"]
    count = lambda rs: f"{sum(r['result'] == 'pass' for r in rs)}/{len(rs)}"
    print(f"\n{model}\n" + "-" * len(model))
    for group, rs in by_group.items():
        print(f"  {group:12} {count([r for r in rs if r['result'] != 'error']):>7}")
    print(f"  {'all':12} {count(graded):>7}   tuned on {count([r for r in graded if not r['held_out']])}, "
          f"held out {count([r for r in graded if r['held_out']])}")
    calls = [c for r in graded for c in r["calls"]]
    if calls:
        times = sorted(r["seconds"] for r in graded)
        looked = sum(len(r["calls"]) > 1 for r in graded)
        total_in = sum(c["input"] for c in calls)
        total_cached = sum(c.get("cached", 0) for c in calls)
        cache_note = f" ({100 * total_cached / total_in:.0f}% cached)" if total_in else ""
        print(f"  time     median {statistics.median(times):.1f}s, slowest {times[-1]:.1f}s; looked something up in {looked}")
        print(f"  tokens   {statistics.mean(sum(c['input'] for c in r['calls']) for r in graded):.0f} in{cache_note}, "
              f"{statistics.mean(sum(c['output'] for c in r['calls']) for r in graded):.0f} out, on average")
        print(f"  replied  {', '.join(sorted({c['replied'] or 'not said' for c in calls}))}")
    for r in runs:
        if r["result"] != "pass":
            shown = r["records"][0]
            print(f"\n  {r['result'].upper()} {r['case']}{' (held out)' if r['held_out'] else ''}\n"
                  f"    typed   {r['typed']}\n    got     {shown}" + (f"\n    why     {r['why']}" if r["why"] else ""))
    print(f"\n  transcripts: {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--model", action="append", help="instead of those in the config; can be repeated")
    ap.add_argument("-k", action="append", default=[], help="only cases with this in their name or group")
    ap.add_argument("-n", type=int, default=1, help="how many times to run each case")
    ap.add_argument("--without", action="append", default=[], choices=SOURCES)
    ap.add_argument("-j", type=int, default=6, help="how many at once")
    args = ap.parse_args()
    if not ZCC.exists():
        sys.exit(f"{ZCC} isn't built")
    cases = [c for c in load_cases() if not args.k or any(k in c["name"] or k in c["group"] for k in args.k)]
    if not SANDBOX:
        runs = [c for c in cases if c.get("run") or "check" in c]
        print(f"no sandbox here, so {len(runs)} cases that run commands are left out")
        cases = [c for c in cases if c not in runs]
    if not cases:
        sys.exit("no cases match")
    user = tomllib.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    KEYS.update(p["key_env"] for p in user.get("providers", {}).values() if "key_env" in p)
    named = user.get("models", {})
    default = "claude/claude-haiku-5-5"
    models = args.model or list(dict.fromkeys([named.get("suggest", default), named.get("lookup", default)]))

    with ThreadPoolExecutor(args.j) as pool:
        check(cases, pool)
        if args.check:
            return
        for model in models:
            runs = list(pool.map(lambda c: attempt(c, model, user, args.without), cases * args.n))
            path = HERE / "results" / f"{time.strftime('%Y%m%d-%H%M%S')}-{re.sub(r'[^A-Za-z0-9.-]+', '-', model)}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"model": model, "without": args.without, "runs": runs}, indent=1, ensure_ascii=False))
            report(model, runs, path)


if __name__ == "__main__":
    main()
