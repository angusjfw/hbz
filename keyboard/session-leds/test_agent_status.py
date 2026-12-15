"""Tests for bin/agent-status, against a scratch store."""

import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin" / "agent-status"


def load(store):
    os.environ["AGENT_STATUS_DIR"] = str(store)
    loader = importlib.machinery.SourceFileLoader("agent_status", str(BIN))
    spec = importlib.util.spec_from_loader("agent_status", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Path(self.tmp.name)
        self.st = load(self.store)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.environ.pop, "AGENT_STATUS_DIR", None)

    def entry(self, session):
        return json.loads((self.store / f"{session}.json").read_text())


class StoreDir(Base):
    def test_override_moves_the_store(self):
        self.assertEqual(self.st.STATE_DIR, str(self.store))


class AgentPanes(Base):
    def test_agent_under_a_wrapper_shell_counts(self):
        rows = [("%1", "100", "bash"), ("%2", "200", "zsh"), ("%3", "300", "2.1.337")]
        listing = "  100 claude\n  200 vim\n    1 /sbin/launchd\n"
        self.assertEqual(self.st.agent_panes(rows, listing),
                         {"%1": True, "%2": False, "%3": True})

    def test_child_by_path_and_pi(self):
        rows = [("%1", "100", "bash"), ("%2", "200", "bash")]
        listing = "100 /opt/homebrew/bin/node\n200 pi\n"
        self.assertEqual(self.st.agent_panes(rows, listing), {"%1": True, "%2": True})

    def test_grandchildren_and_lookalikes_dont(self):
        rows = [("%1", "100", "bash")]
        self.assertEqual(self.st.agent_panes(rows, "101 claude\n100 pico\n"), {"%1": False})


class Siblings(Base):
    """Two amx agents in one session: tmux names both panes `bash`."""

    def setUp(self):
        super().setUp()
        self.st.claude_panes = lambda session: {"%1": True, "%2": True, "%9": False}

    def event(self, event, sid, pane):
        self.st.apply_event(event, {"cwd": "/tmp"}, "s", sid, pane)

    def test_an_event_keeps_the_sibling(self):
        self.event("UserPromptSubmit", "a", "%1")
        self.event("Stop", "b", "%2")
        claudes = self.entry("s")["claudes"]
        self.assertEqual({sid: c["state"] for sid, c in claudes.items()},
                         {"a": "working", "b": "done"})

    def test_a_dead_pane_is_still_pruned(self):
        self.event("UserPromptSubmit", "a", "%9")
        self.event("Stop", "b", "%2")
        self.assertEqual(set(self.entry("s")["claudes"]), {"b"})

    def test_session_end_with_a_sibling_running_is_not_off(self):
        self.event("SessionStart", "a", "%1")
        self.st.claude_panes = lambda session: {"%1": True, "%2": True}
        entry = self.entry("s")
        entry["claudes"] = {}
        (self.store / "s.json").write_text(json.dumps(entry))
        self.event("SessionEnd", "a", "%1")
        self.assertNotEqual(self.entry("s")["state"], "off")


if __name__ == "__main__":
    unittest.main()
