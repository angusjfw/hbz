"""Tests for bin/agent-status, against a scratch store.

AGENT_STATUS_BIN runs them against another copy of the CLI.
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

BIN = os.environ.get("AGENT_STATUS_BIN") or str(Path(__file__).resolve().parent / "bin" / "agent-status")


def load(store):
    os.environ["AGENT_STATUS_DIR"] = str(store)
    loader = importlib.machinery.SourceFileLoader("agent_status", BIN)
    spec = importlib.util.spec_from_loader("agent_status", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Base(unittest.TestCase):
    """A fake tmux: `self.panes` is what session_panes reports for the
    session "s", and events come from `self.pane`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Path(self.tmp.name)
        self.st = load(self.store)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.environ.pop, "AGENT_STATUS_DIR", None)
        self.panes = {}
        self.st.session_panes = lambda session: (
            {p: dict(info) for p, info in self.panes.items()} if session == "s" else None)
        self.st.current_tmux_session = lambda: "s"

    def pane(self, pane, agent=True, name="", by=""):
        self.panes[pane] = {"agent": agent, "name": name, "spawned_by": by}

    def event(self, event, sid, pane, session="s"):
        self.st.apply_event(event, {"cwd": "/tmp"}, session, sid, pane)

    def entry(self, session="s"):
        return json.loads((self.store / f"{session}.json").read_text())

    def rows(self, session="s"):
        """name -> row, agents and held panes alike."""
        e = self.entry(session)
        return {r["name"]: r for r in [*e["claudes"].values(), *e["held"].values()]}

    def in_pane(self, pane, fn):
        os.environ["TMUX_PANE"] = pane
        try:
            return fn()
        finally:
            os.environ.pop("TMUX_PANE", None)


class StoreDir(Base):
    def test_override_moves_the_store(self):
        self.assertEqual(self.st.STATE_DIR, str(self.store))


class AgentPanes(Base):
    def test_agent_under_a_wrapper_shell_counts(self):
        rows = [("%1", "100", "bash"), ("%2", "200", "zsh"), ("%3", "300", "2.1.337")]
        listing = "  100 claude\n  200 vim\n    1 /sbin/launchd\n"
        self.assertEqual(self.st.agent_panes(rows, listing),
                         {"%1": True, "%2": False, "%3": True})

    def test_child_by_path_and_pi_and_agy(self):
        rows = [("%1", "100", "bash"), ("%2", "200", "bash"), ("%3", "300", "agy")]
        listing = "100 /opt/homebrew/bin/node\n200 pi\n"
        self.assertEqual(self.st.agent_panes(rows, listing), {"%1": True, "%2": True, "%3": True})

    def test_grandchildren_and_lookalikes_dont(self):
        rows = [("%1", "100", "bash")]
        self.assertEqual(self.st.agent_panes(rows, "101 claude\n100 pico\n"), {"%1": False})


class Panes(Base):
    def test_each_pane_has_its_own_state_and_key(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api", by="s")
        self.event("UserPromptSubmit", "a", "%1")
        self.event("Stop", "b", "%2")
        rows = self.rows()
        self.assertEqual(rows["s"]["state"], "working")
        self.assertEqual(rows["s-api"]["state"], "done")
        self.assertEqual(rows["s-api"]["label"], "api")
        self.assertEqual(rows["s-api"]["spawned_by"], "s")
        self.assertNotEqual(rows["s"]["slot"], rows["s-api"]["slot"])
        # older readers still see the session's key and the aggregate
        self.assertEqual(self.entry()["slot"], rows["s"]["slot"])
        self.assertEqual(self.entry()["state"], "working")

    def test_hand_started_panes_are_named_session_then_pane_id(self):
        self.pane("%1")
        self.pane("%2")
        self.event("SessionStart", "a", "%1")
        self.event("SessionStart", "b", "%2")
        self.assertEqual(set(self.rows()), {"s", "%2"})

    def test_a_gone_pane_is_pruned_and_a_shell_pane_is_not(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api")
        self.pane("%3", name="s-old")
        self.event("UserPromptSubmit", "a", "%1")
        self.event("UserPromptSubmit", "b", "%2")
        self.event("UserPromptSubmit", "c", "%3")
        del self.panes["%3"]
        self.pane("%2", agent=False, name="s-api")  # crashed, pane lives on
        self.event("Stop", "a", "%1")
        self.assertEqual(set(self.rows()), {"s", "s-api"})
        # its last state would read as busy: it's an error, keeping its key
        self.assertEqual(self.rows()["s-api"]["state"], "error")
        self.assertTrue(self.rows()["s-api"]["slot"])

    def test_a_pane_id_name_is_not_remembered(self):
        self.pane("%1")
        self.pane("%2")
        self.event("SessionStart", "a", "%1")
        self.event("SessionStart", "b", "%2")
        self.assertTrue(self.rows()["%2"]["slot"])
        self.assertEqual(set(self.st.read_slot_memory()), {"s"})

    def test_no_pane_no_row(self):
        os.environ.pop("TMUX_PANE", None)
        os.environ["TMUX"] = "x"
        self.addCleanup(os.environ.pop, "TMUX", None)
        stdin = io.StringIO(json.dumps({"hook_event_name": "Stop", "session_id": "a"}))
        import sys
        real, sys.stdin = sys.stdin, stdin
        try:
            self.assertEqual(self.st.cmd_event(), 0)
        finally:
            sys.stdin = real
        self.assertFalse((self.store / "s.json").exists())

    def test_daemon_hook_outside_tmux_resolves_bound_pane(self):
        os.environ.pop("TMUX", None)
        os.environ.pop("TMUX_PANE", None)
        self.pane("%2", name="s-api")
        self.st.resolve_pane_by_session_id = lambda sid: ("s", "%2") if sid == "conv-1" else (None, None)
        import sys
        for payload, expected in (
            ({"hookEventName": "SessionStart", "conversationId": "conv-1", "cwd": "/tmp"}, "idle"),
            ({"hookEventName": "PreInvocation", "conversationId": "conv-1", "cwd": "/tmp"}, "working"),
            ({"hookEventName": "Stop", "conversationId": "conv-1", "cwd": "/tmp"}, "done"),
        ):
            real, sys.stdin = sys.stdin, io.StringIO(json.dumps(payload))
            try:
                self.assertEqual(self.st.cmd_event(), 0)
            finally:
                sys.stdin = real
            self.assertEqual(self.rows()["s-api"]["state"], expected)
        # Unbound conversation (e.g. app-only) is ignored cleanly.
        real, sys.stdin = sys.stdin, io.StringIO(json.dumps({"hookEventName": "PreInvocation", "conversationId": "app-only"}))
        try:
            self.assertEqual(self.st.cmd_event(), 0)
        finally:
            sys.stdin = real
        self.assertEqual(set(self.entry()["claudes"]), {"conv-1"})

    def test_a_new_agent_in_the_pane_replaces_the_old_and_keeps_the_key(self):
        self.pane("%1", name="s")
        self.event("SessionStart", "a", "%1")
        slot = self.rows()["s"]["slot"]
        self.event("SessionStart", "nested", "%1")
        e = self.entry()
        self.assertEqual(set(e["claudes"]), {"nested"})
        self.assertEqual(e["claudes"]["nested"]["slot"], slot)

    def test_session_end_leaves_the_pane_holding_its_key(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api")
        self.event("SessionStart", "a", "%1")
        self.event("SessionStart", "b", "%2")
        slot = self.rows()["s-api"]["slot"]
        self.event("SessionEnd", "b", "%2")
        e = self.entry()
        self.assertNotIn("b", e["claudes"])
        self.assertEqual(e["held"]["%2"]["state"], "off")
        self.event("SessionStart", "b2", "%2")
        self.assertEqual(self.rows()["s-api"]["slot"], slot)
        self.assertEqual(self.entry()["held"], {})

    def test_last_agent_ending_parks_the_session_off(self):
        self.pane("%1", name="s")
        self.event("SessionStart", "a", "%1")
        self.event("SessionEnd", "a", "%1")
        self.assertEqual(self.entry()["state"], "off")

    def test_session_end_with_an_unreported_agent_running_is_not_off(self):
        self.pane("%1", name="s")
        self.pane("%2")
        self.event("SessionStart", "a", "%1")
        self.event("SessionEnd", "a", "%1")
        self.assertNotEqual(self.entry()["state"], "off")


class Migration(Base):
    def test_an_old_entry_keeps_its_key_on_the_first_agent(self):
        (self.store / "s.json").write_text(json.dumps(
            {"tmux_session": "s", "slot": 4, "label": "s", "state": "idle",
             "claudes": {"a": {"state": "idle", "pane_id": "%1"}}}))
        self.pane("%1")
        self.pane("%2", name="s-api")
        self.event("SessionStart", "b", "%2")
        rows = self.rows()
        self.assertEqual(rows["s"]["slot"], 4)
        self.assertNotEqual(rows["s-api"]["slot"], 4)

    def test_old_entries_hold_their_keys_against_new_panes(self):
        (self.store / "other.json").write_text(json.dumps(
            {"tmux_session": "other", "slot": 1, "state": "idle", "claudes": {}}))
        self.pane("%1", name="s")
        self.event("SessionStart", "a", "%1")
        self.assertNotEqual(self.rows()["s"]["slot"], 1)


class Slots(Base):
    def test_a_rebuilt_worker_reclaims_its_key_by_name(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api")
        self.event("SessionStart", "a", "%1")
        self.event("SessionStart", "b", "%2")
        slot = self.rows()["s-api"]["slot"]
        self.st.cmd_drop("s")
        self.panes = {}
        self.pane("%8", name="s")
        self.pane("%9", name="s-api")
        self.event("SessionStart", "b", "%9")
        self.event("SessionStart", "a", "%8")
        self.assertEqual(self.rows()["s-api"]["slot"], slot)

    def test_a_full_board_gives_a_session_pane_a_workers_key(self):
        self.st.MAX_SLOTS, self.st.LEFT_FIRST_SLOT = 2, 2
        self.pane("%1", name="s")
        self.pane("%2", name="s-api")
        self.event("SessionStart", "a", "%1")
        self.event("SessionStart", "b", "%2")
        worker_slot = self.rows()["s-api"]["slot"]
        self.pane("%3", name="s-more")
        self.event("SessionStart", "c", "%3")
        self.assertIsNone(self.rows()["s-more"]["slot"])
        # a second session's own pane takes the worker's key
        self.panes_t = {"%5": {"agent": True, "name": "t", "spawned_by": ""}}
        sp = self.st.session_panes
        self.st.session_panes = lambda session: self.panes_t if session == "t" else sp(session)
        self.event("SessionStart", "d", "%5", session="t")
        self.assertEqual(self.rows("t")["t"]["slot"], worker_slot)
        self.assertIsNone(self.rows()["s-api"]["slot"])

    def test_park_and_clear_by_worker_name(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api")
        self.event("SessionStart", "a", "%1")
        self.event("SessionStart", "b", "%2")
        slot = self.rows()["s-api"]["slot"]
        self.assertEqual(self.st.park_slot("s-api"), slot)
        self.st.cmd_clear("s-api")
        self.assertIsNone(self.rows()["s-api"]["slot"])
        self.assertNotIn("s-api", self.st.read_slot_memory())
        self.assertTrue((self.store / "s.json").exists())

    def test_slot_pins_a_worker(self):
        self.pane("%2", name="s-api")
        self.event("SessionStart", "b", "%2")
        self.assertEqual(self.st.cmd_slot("s-api", "9"), 0)
        self.assertEqual(self.rows()["s-api"]["slot"], 9)


class Launch(Base):
    def test_start_lists_a_worker_in_a_session_already_listed(self):
        self.pane("%1", name="s")
        self.event("SessionStart", "a", "%1")
        self.pane("%2", agent=False, name="s-api")
        self.in_pane("%2", self.st.cmd_start)
        self.assertEqual(self.entry()["held"]["%2"]["state"], "starting")
        self.assertEqual(self.entry()["state"], "idle")
        self.in_pane("%2", self.st.cmd_unstart)
        self.assertEqual(self.entry()["held"], {})

    def test_start_then_hook_keeps_the_key(self):
        self.pane("%2", agent=False, name="s-api")
        self.in_pane("%2", self.st.cmd_start)
        self.assertEqual(self.entry()["state"], "starting")
        slot = self.rows()["s-api"]["slot"]
        self.pane("%2", name="s-api")
        self.event("SessionStart", "b", "%2")
        self.assertEqual(self.rows()["s-api"]["slot"], slot)
        self.assertEqual(self.entry()["held"], {})
        self.in_pane("%2", self.st.cmd_unstart)  # the hook moved it on
        self.assertEqual(self.rows()["s-api"]["state"], "idle")

    def test_unstart_of_the_only_pane_drops_the_session(self):
        self.pane("%1", agent=False)
        self.in_pane("%1", self.st.cmd_start)
        self.in_pane("%1", self.st.cmd_unstart)
        self.assertFalse((self.store / "s.json").exists())

    def test_start_leaves_a_pane_an_agent_runs_in(self):
        self.pane("%1", name="s")
        self.event("UserPromptSubmit", "a", "%1")
        self.in_pane("%1", self.st.cmd_start)  # a nested claude -p
        self.assertEqual(self.entry()["claudes"]["a"]["state"], "working")
        self.assertEqual(self.entry()["held"], {})


class Renderer(Base):
    def test_demote_one_pane_or_all(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api")
        self.event("Stop", "a", "%1")
        self.event("Stop", "b", "%2")
        self.st.cmd_demote("s", "%2")
        rows = self.rows()
        self.assertEqual((rows["s"]["state"], rows["s-api"]["state"]), ("done", "idle"))
        self.st.cmd_demote("s")
        self.assertEqual({r["state"] for r in self.rows().values()}, {"idle"})
        self.assertEqual(self.entry()["state"], "idle")

    def test_set_and_drop_a_pane(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api")
        self.event("SessionStart", "a", "%1")
        self.event("SessionStart", "b", "%2")
        self.assertEqual(self.st.cmd_set("s", "error", "%2"), 0)
        self.assertEqual(self.rows()["s-api"]["state"], "error")
        self.assertEqual(self.entry()["state"], "error")
        self.st.cmd_drop("s", "%2")
        self.assertEqual(set(self.rows()), {"s"})

    def test_set_only_if_avoids_racing_newer_state(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api")
        self.event("UserPromptSubmit", "a", "%1")
        self.event("Stop", "b", "%2")
        self.assertEqual(self.st.cmd_set("s", "needs_input", "%1"), 0)
        self.assertEqual(self.entry()["state"], "needs_input")
        # Session-wide conditional clear flips only the needs_input pane, keeping %2 done.
        self.assertEqual(self.st.cmd_set("s", "working", only_if="needs_input"), 0)
        self.assertEqual((self.rows()["s"]["state"], self.rows()["s-api"]["state"]), ("working", "done"))
        self.assertEqual(self.entry()["state"], "working")
        # Once %1 has finished, a stale conditional clear does not overwrite done.
        self.event("Stop", "a", "%1")
        self.assertEqual(self.st.cmd_set("s", "working", "%1", only_if="needs_input"), 0)
        self.assertEqual(self.rows()["s"]["state"], "done")

    def test_list_indents_workers(self):
        self.pane("%1", name="s")
        self.pane("%2", name="s-api", by="s")
        self.event("SessionStart", "a", "%1")
        self.event("Stop", "b", "%2")
        out = io.StringIO()
        with redirect_stdout(out):
            self.st.cmd_list()
        lines = out.getvalue().splitlines()
        self.assertIn("idle", lines[0])
        self.assertIn("s  (s)", lines[0])
        self.assertRegex(lines[1], r"^ .\s{4}done\s+api  ← s$")


if __name__ == "__main__":
    unittest.main()
