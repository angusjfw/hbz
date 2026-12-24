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
CRATE = HERE.parent.parent
BIN = Path(os.environ.get("ZCC_BIN", CRATE / "target/debug/zcc"))
FAKE = HERE / "fake-zcc"
BREW = Path(os.environ.get("HOMEBREW_PREFIX", "/opt/homebrew"))
SUBSTRING_SEARCH = Path.home() / ".zsh-history-substring-search.zsh"

NEEDED = [BIN, SUBSTRING_SEARCH, BREW / "opt/zsh-vi-mode", BREW / "share/zsh/site-functions/prompt_pure_setup"]
MISSING = [str(p) for p in NEEDED if not p.exists()] + [t for t in ("tmux", "zsh", "fzf") if not shutil.which(t)]

PROMPT = "❯"
KEYS = {"tab": "Tab", "up": "Up", "down": "Down", "enter": "Enter", "esc": "Escape", "toggle": "C-g",
        "ctrl-c": "C-c", "backspace": "BSpace"}


class Home:
    """A temporary home directory, and the environment for a shell in it."""

    def __init__(self, env=None, history=(), files=None, fake=True, work="work"):
        self._tmp = tempfile.TemporaryDirectory(prefix="zcc-test-", ignore_cleanup_errors=True)
        self.home = Path(self._tmp.name).resolve()
        self.work = self.home / work
        self.fake = self.home / "fake"
        self.state = self.home / ".local/state/zcc"
        for d in (self.work, self.fake, self.home / "tmp"):
            d.mkdir(parents=True)
        shutil.copy(HERE / "rc.zsh", self.home / ".zshrc")
        (self.home / ".zsh_history").write_text(
            "".join(f": {1700000000 + i}:0;{line}\n" for i, line in enumerate(history)))
        for name, text in (files or {}).items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

        self.env = {
            "HOME": str(self.home), "ZDOTDIR": str(self.home), "TMPDIR": str(self.home / "tmp"),
            "PATH": f"{BREW}/bin:/usr/bin:/bin:/usr/sbin:/sbin", "TERM": "xterm-256color", "EDITOR": "vi",
            "LANG": "en_GB.UTF-8", "LC_ALL": "en_GB.UTF-8",
            "BREW": str(BREW), "SUBSTRING_SEARCH": str(SUBSTRING_SEARCH),
            "COMPDUMP": str(self.home / "compdump"), "ZCC_BIN": str(BIN),
        }
        if fake:
            self.env |= {"FAKE": str(self.fake), "FAKE_ZCC": str(FAKE)}
        self.env |= env or {}

    def close(self):
        self._tmp.cleanup()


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
    def shell(self, **options):
        sh = Shell(**options)
        self.addCleanup(sh.close)
        return sh
