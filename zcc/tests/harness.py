"""A real zsh with the plugins in daily use, in a private tmux server.

Nothing of the user's is touched: the environment is built from scratch, and
HOME, ZDOTDIR and the history file are temporary.
"""

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRATE = HERE.parent
BIN = Path(os.environ.get("ZCC_BIN", CRATE / "target/debug/zcc"))
FAKE = HERE / "fake-zcc"
BREW = Path(os.environ.get("HOMEBREW_PREFIX") or next(
    (p for p in ("/opt/homebrew", "/home/linuxbrew/.linuxbrew") if Path(p).exists()),
    "/opt/homebrew",
))
SUBSTRING_SEARCH = Path.home() / ".zsh-history-substring-search.zsh"
PURE_FPATH = next(
    (p for p in (
        BREW / "share/zsh/site-functions",
        Path.home() / ".npm-global/lib/node_modules/pure-prompt",
        Path.home() / ".npm-global/lib/node_modules/pure-prompt/functions",
    ) if (p / "prompt_pure_setup").exists()),
    None,
)
ZVM = next(
    (p for p in (
        BREW / "opt/zsh-vi-mode/share/zsh-vi-mode/zsh-vi-mode.plugin.zsh",
        BREW / "share/zsh-vi-mode/zsh-vi-mode.plugin.zsh",
    ) if p.exists()),
    None,
)

NEEDED = [BIN, SUBSTRING_SEARCH]
SEARCH_PATH = f"{BREW}/bin:/usr/local/bin:{os.environ.get('PATH', '')}"
MISSING = ([str(p) for p in NEEDED if not p.exists()]
           + (["prompt_pure_setup"] if PURE_FPATH is None else [])
           + [t for t in ("tmux", "zsh", "fzf") if not shutil.which(t, path=SEARCH_PATH)])

PROMPT = "❯"
KEYS = {"tab": "Tab", "up": "Up", "down": "Down", "enter": "Enter", "esc": "Escape", "toggle": "C-g",
        "ctrl-c": "C-c", "backspace": "BSpace"}


class Home:
    """A temporary home directory, and the environment for a shell in it."""

    def __init__(self, env=None, history=(), files=None, fake=True, work="work", config=None):
        self._tmp = tempfile.TemporaryDirectory(prefix="zcc-test-", ignore_cleanup_errors=True)
        self.home = Path(self._tmp.name).resolve()
        self.work = self.home / work
        self.fake = self.home / "fake"
        self.state = self.home / ".local/state/zcc"
        for d in (self.work, self.fake, self.home / "tmp"):
            d.mkdir(parents=True)
        shutil.copy(HERE / "rc.zsh", self.home / ".zshrc")
        if config is not None:
            self.config(**config) if isinstance(config, dict) else self.config(config)
        (self.home / ".zsh_history").write_text(
            "".join(f": {1700000000 + i}:0;{line}\n" for i, line in enumerate(history)))
        for name, text in (files or {}).items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

        self.env = {
            "HOME": str(self.home), "ZDOTDIR": str(self.home), "TMPDIR": str(self.home / "tmp"),
            "PATH": f"{BREW}/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "TERM": "xterm-256color", "EDITOR": "vi",
            "LANG": "en_GB.UTF-8", "LC_ALL": "en_GB.UTF-8",
            "BREW": str(BREW), "PURE_FPATH": str(PURE_FPATH or ""), "ZVM": str(ZVM or ""),
            "SUBSTRING_SEARCH": str(SUBSTRING_SEARCH),
            "COMPDUMP": str(self.home / "compdump"), "ZCC_BIN": str(BIN),
        }
        self.env["FAKE"] = str(self.fake)
        if fake:
            self.env["FAKE_ZCC"] = str(FAKE)
        self.env |= env or {}

    def close(self):
        self._tmp.cleanup()

    # --- the real zcc, with a model that follows rules

    def config(self, text="", model="fake/m", deep=None, context='directories = "allow"', record=""):
        """Writes the config: every job uses `model`, and `fake` is fake-model."""
        path = self.home / ".config/zcc/config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        deep_model = deep or model
        path.write_text(
            f'delay_ms = 80\n{text}\n'
            f'[models]\nsuggest = "{model}"\nlookup = "{model}"\ndeep = "{deep_model}"\nnotes = "{model}"\n'
            f'[providers.fake]\nkind = "command"\nargv = ["{HERE / "fake-model"}"]\n'
            f'[context]\n{context}\n[record]\n{record}\n')

    def model(self, *rules):
        """Pairs of a pattern to find in the prompt and the reply; first match wins."""
        (self.fake / "rules").write_text(json.dumps(
            [[pattern, reply if isinstance(reply, str) else json.dumps(reply)] for pattern, reply in rules]))

    def prompts(self):
        path = self.fake / "prompts"
        return [json.loads(p) for p in path.read_text().splitlines()] if path.exists() else []

    def zcc(self, *args, fields=None, cwd=None, env=None):
        data = "".join(f"{k}={v}\0" for k, vs in (fields or {}).items() for v in (vs if isinstance(vs, list) else [vs]))
        return subprocess.run([str(BIN), *args], input=data, cwd=cwd or self.work, env=self.env | (env or {}),
                              capture_output=True, text=True, timeout=30)

    def suggest(self, buffer, line="1-1-1", **fields):
        """One request without a shell. Starts the line if it hasn't been."""
        if not (self.state / "lines" / line).exists():
            begun = self.zcc("begin", "--line", line, "--cwd", str(self.work))
            assert begun.returncode == 0, begun.stderr
        out = self.zcc("suggest", fields={"line": line, "cwd": self.work, "buffer": buffer, "delay": 0,
                                          "histfile": self.home / ".zsh_history", **fields})
        return out.stdout.split("\0")[:-1]

    def finish(self, command, line="1-1-1", status=0, accepted="", session="s"):
        self.zcc("finish", fields={"line": line, "session": session, "cwd": self.work, "status": status,
                                   "command": command, "accepted": accepted})

    def kept(self):
        """Everything in the state directory, as text."""
        return "\n".join(p.read_text() for p in sorted(self.state.rglob("*")) if p.is_file())


class Shell(Home):
    """One zsh in one tmux window. Typing goes through real key presses."""

    def __init__(self, width=100, **options):
        super().__init__(**options)
        self.socket = f"zcc-test-{uuid.uuid4().hex[:8]}"
        self.tmux("-f", "/dev/null", "new-session", "-d", "-x", str(width), "-y", "40", "-c", str(self.work), "zsh")
        self.wait(lambda: PROMPT in self.screen(), "a prompt", 20)
        self.settle()

    def tmux(self, *args):
        return subprocess.run(["tmux", "-L", self.socket, *args], env=self.env, capture_output=True, text=True).stdout

    def close(self):
        self.tmux("kill-server")
        super().close()

    # --- input

    def type(self, text):
        self.tmux("send-keys", "-l", "--", text)

    def press(self, *keys):
        for key in keys:
            self.tmux("send-keys", KEYS.get(key, key))

    def paste(self, text):
        self.tmux("set-buffer", "--", text)
        self.tmux("paste-buffer", "-p")

    def run(self, line):
        self.type(line)
        self.press("enter")

    # --- output

    def screen(self, colour=False):
        return self.tmux("capture-pane", "-p", "-S", "-", *(["-e"] if colour else [])).rstrip()

    def line(self):
        """What follows the last prompt, joined across wraps."""
        text = self.tmux("capture-pane", "-p", "-J").rstrip()
        return text.rsplit(PROMPT, 1)[-1].strip(" \xa0")

    def wait(self, check, what, timeout=6):
        end = time.time() + timeout
        while time.time() < end:
            if check():
                return
            time.sleep(0.03)
        what = what() if callable(what) else what
        raise AssertionError(f"timed out waiting for {what}\n--- screen\n{self.screen()}\n--- log\n{self.log()}")

    def shows(self, text, timeout=6):
        self.wait(lambda: text in self.line(), f"{text!r} in the line", timeout)

    def line_is(self, text, timeout=6):
        self.wait(lambda: self.line() == text, lambda: f"the line to be {text!r}, not {self.line()!r}", timeout)

    def settle(self, quiet=0.25):
        """Wait until the screen has stopped changing."""
        last, since = None, time.time()
        while time.time() - since < quiet:
            now = self.screen(colour=True)
            if now != last:
                last, since = now, time.time()
            time.sleep(0.03)

    def log(self):
        path = self.fake / "log"
        return path.read_text() if path.exists() else ""

    def calls(self, kind):
        """What each call of one kind was sent, as a list of fields."""
        calls = [json.loads(c) for c in self.log().splitlines()]
        return [c[1:] for c in calls if c[0] == kind]

    def bindings(self):
        """Every binding, asked for by a key press so the line is left alone."""
        out = self.home / "keys"
        out.unlink(missing_ok=True)
        self.press("C-x", "C-k")
        self.wait(out.exists, "the bindings")
        return out.read_text()

    def lines(self):
        """The line context files that exist."""
        folder = self.state / "lines"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


@unittest.skipIf(MISSING, f"not installed: {', '.join(MISSING)}")
class ShellTest(unittest.TestCase):
    maxDiff = None

    def shell(self, **options):
        sh = Shell(**options)
        self.addCleanup(sh.close)
        return sh


@unittest.skipIf(not BIN.exists(), "run cargo build first")
class BinaryTest(unittest.TestCase):
    """zcc run directly, with no shell."""

    maxDiff = None

    def home(self, context='directories = "allow"', **options):
        home = Home(fake=False, **options)
        self.addCleanup(home.close)
        home.config(context=context)
        return home
