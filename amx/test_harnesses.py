"""Agent adapters and generic commands share tmux lifecycle, not resume semantics."""

import argparse
import contextlib
import io
import json
import os
import shlex
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_amx import chosen, load_cm
import test_startup

SID = "11111111-2222-3333-4444-555555555555"
OTHER = "11111111-2222-3333-4444-555556666666"
PREFIX = SID[:29] + "..."


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cm = load_cm(self.root / "state")
        self.home = self.root / "codex"
        self.home.mkdir()
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.home), "CODEX_SQLITE_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def index(self, rows):
        with contextlib.closing(sqlite3.connect(self.home / "state_5.sqlite")) as db:
            db.execute("CREATE TABLE threads (id TEXT, cwd TEXT)")
            db.executemany("INSERT INTO threads VALUES (?, ?)", rows)
            db.commit()

    def test_codex_classification(self):
        for args in ("codex", "codex --model example", "/opt/bin/codex resume " + SID,
                     "node /opt/node_modules/@openai/codex/bin/codex.js"):
            self.assertEqual(self.cm.classify(args), "codex")
        self.assertEqual(self.cm.classify("codex-helper"), "cmd")

    def test_agy_classification(self):
        for args in ("agy", "/home/me/.local/bin/agy --model gemini-helium", f"agy --resume {SID}"):
            self.assertEqual(self.cm.classify(args), "agy")
        for args in ("agy-helper", "myagy", "python agy.py"):
            self.assertEqual(self.cm.classify(args), "cmd")

    def test_agy_launch_and_resume_lines(self):
        line = self.cm.launch_line("agy", "", "gemini-helium", "low", "task", "/tmp/b f.md", ["--foo"])
        self.assertEqual(line, "agy --model gemini-helium --effort low --foo -i \"$(cat '/tmp/b f.md')\"")
        self.assertNotIn("--session-id", line)
        self.assertNotIn("--name", line)
        self.assertEqual(
            shlex.split(self.cm.resume_line("agy", SID, "medium", "task", ["--foo"], model="gemini-4-neon")),
            ["agy", "--model", "gemini-4-neon", "--effort", "medium", "--resume", SID, "--foo"],
        )
        self.assertEqual(shlex.split(self.cm.resume_line("agy", SID)), ["agy", "--resume", SID])

    def test_argv_session_id_variants(self):
        self.assertEqual(self.cm.argv_session_id(f"agy --resume {SID}"), SID)
        self.assertEqual(self.cm.argv_session_id(f"agy --conversation={SID}"), SID)
        self.assertEqual(self.cm.argv_session_id(f"agy --conversation {SID}"), SID)
        self.assertEqual(self.cm.argv_session_id(f"agy -r {SID}"), SID)
        self.assertEqual(self.cm.argv_session_id(f"agy -r={SID}"), SID)
        self.assertIsNone(self.cm.argv_session_id("agy -r --model gemini-helium"))
        self.assertIsNone(self.cm.argv_session_id("agy --foo-r bar"))

    def test_agy_transcripts_filter_cwd_and_subagents(self):
        agy_dir = self.root / "agy-data"
        agy_dir.mkdir()
        work_dir = self.root / "my repo"
        work_dir.mkdir()
        other_dir = self.root / "other"
        other_dir.mkdir()
        sub_id = "22222222-2222-3333-4444-555555555555"
        missing_id = "33333333-2222-3333-4444-555555555555"
        for cid in (SID, OTHER, sub_id):
            p = agy_dir / "brain" / cid / ".system_generated/logs/transcript.jsonl"
            p.parent.mkdir(parents=True)
            p.write_text('{"step": 1}\n')
        with contextlib.closing(sqlite3.connect(agy_dir / "conversation_summaries.db")) as db:
            db.execute("CREATE TABLE conversation_summaries "
                       "(conversation_id TEXT, workspace_uris TEXT, parent_conversation_id TEXT, non_top_level INTEGER)")
            db.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)", [
                (SID, json.dumps([work_dir.resolve().as_uri()]), "", 0),
                (OTHER, json.dumps([other_dir.resolve().as_uri()]), "", 0),
                (sub_id, json.dumps([work_dir.resolve().as_uri()]), SID, 1),
                (missing_id, json.dumps([work_dir.resolve().as_uri()]), "", 0),
            ])
            db.commit()
        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": str(agy_dir)}):
            expected = agy_dir / "brain" / SID / ".system_generated/logs/transcript.jsonl"
            self.assertEqual(self.cm.transcript_files("agy", str(work_dir)), [(expected, SID)])
            self.assertEqual(self.cm.transcript_files("agy", str(work_dir) + "/"), [(expected, SID)])

    def test_agy_store_sid_ignores_non_uuid_and_reads_argv(self):
        self.cm.REGISTRY.parent.mkdir(parents=True)
        self.cm.REGISTRY.write_text("# Sessions\n\n## task\nharness: agy\ntmux_session: task\n")
        self.cm.pane_rows = lambda target=None: [dict(session="task", window=1, pane=0, pane_id="%1",
            pane_pid=10, tty="t", cwd="/work", title="Antigravity CLI", managed_harness="agy")]
        self.cm.ps_table = lambda: [(10, 1, "t", f"agy --conversation={SID}")]
        self.cm.store_by_pane = lambda _: {"%1": ("unknown", "idle")}
        pane = self.cm.inspect_panes("task")[0]
        self.assertEqual((pane["session_id"], pane["id_source"]), (SID, "argv"))

    def test_agy_identify_requires_uuid(self):
        self.cm.REGISTRY.parent.mkdir(parents=True)
        self.cm.REGISTRY.write_text("# Sessions\n\n## task\nharness: agy\ntmux_session: task\n")
        self.cm.pane_rows = lambda target=None: [dict(session="task", window=1, pane=0, pane_id="%1",
            pane_pid=10, tty="t", cwd="/work", title="", managed_harness="agy")]
        self.cm.ps_table = lambda: [(10, 1, "t", "agy")]
        self.cm.store_by_pane = lambda _: {}
        self.cm.has_session = lambda _: True
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            self.cm.main(["identify", "task", "--pane", "%1", "--session-id", "not-a-uuid"])
        self.assertIn("agy needs a full UUID", err.getvalue())

    def test_codex_launch_uses_native_flags(self):
        parts = shlex.split(self.cm.launch_line("codex", "", "example", "high", "task"))
        self.assertEqual(parts, ["codex", "-c", self.cm.CODEX_TITLE_CONFIG, "--model", "example",
                                 "-c", 'model_reasoning_effort="high"'])
        self.assertNotIn("--session-id", parts)
        self.assertNotIn("--name", parts)
        self.assertEqual(shlex.split(self.cm.resume_line("codex", SID))[:3], ["codex", "resume", SID])

    def test_generic_shell_command_is_preserved(self):
        command = "printf '%s\\n' 'space and ; $literal' | tee result; sleep 60"
        self.assertEqual(shlex.split(self.cm.launch_line("command", "", command=command)),
                         ["/bin/sh", "-c", command])
        with self.assertRaisesRegex(self.cm.CmError, "no conversation resume"):
            self.cm.resume_line("command", SID)

    def test_full_native_title(self):
        self.assertEqual(self.cm.codex_pane_id({"title": SID, "cwd": "/work"}), SID)
        for title in ("Discuss " + SID, SID + " trailing", "codex", "", "1111..."):
            self.assertIsNone(self.cm.codex_pane_id({"title": title, "cwd": "/work"}))

    def test_native_prefix_resolves_only_one_persisted_id(self):
        self.index([(SID, "/work"), (OTHER, "/other")])
        self.assertEqual(self.cm.codex_pane_id({"title": PREFIX, "cwd": "/work"}), SID)
        self.assertIsNone(self.cm.codex_pane_id({"title": PREFIX, "cwd": "/missing"}))

    def test_ambiguous_prefix_is_not_guessed(self):
        self.index([(SID, "/work"), (OTHER, "/work")])
        self.assertIsNone(self.cm.codex_pane_id({"title": PREFIX, "cwd": "/work", "managed_id": SID}))

    def test_rollout_fallback(self):
        d = self.home / "sessions" / "year"
        d.mkdir(parents=True)
        path = d / f"rollout-date-{SID}.jsonl"
        path.write_text(json.dumps({"type": "session_meta", "payload": {"id": SID, "cwd": "/work"}}) + "\n")
        self.assertEqual(self.cm.codex_pane_id({"title": PREFIX, "cwd": "/work"}), SID)
        self.assertEqual(self.cm.transcript_files("codex", "/work"), [(path, SID)])
        self.assertEqual(self.cm.transcript_files("codex", "/other"), [])

    def test_unknown_title_cannot_use_newest_session(self):
        self.index([(SID, "/work")])
        self.assertIsNone(self.cm.codex_pane_id({"title": "codex", "cwd": "/work"}))

    def test_invalid_input_fails_before_creating_tmux(self):
        self.cm.tmux = lambda *args, **kw: self.fail("must validate before tmux")
        invalid = [
            ["--command", ""], ["--command", "echo a\necho b"],
            ["--command", "sleep 60", "--model", "example"],
            ["--command", "sleep 60", "--harness", "codex"],
            ["--harness", "pi", "--timeout", "nan"],
            ["--harness", "pi", "--timeout", "0"],
        ]
        for args in invalid:
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                self.cm.main(chosen(["spawn", "--id", "task", "--cwd", str(self.root), *args]))
            self.assertEqual(error.exception.code, 2)

    def test_agent_spawn_must_choose_model_and_effort(self):
        self.cm.tmux = lambda *args, **kw: self.fail("must refuse before tmux")
        self.cm.check_memory_budget = lambda force: None
        for harness, extra, needed in (("claude", [], "--model and --effort"),
                                       ("pi", ["--model", "default"], "--effort"),
                                       ("codex", ["--effort", "low"], "--model"),
                                       ("agy", ["--model", "gemini-helium"], "--effort")):
            with self.subTest(harness=harness), contextlib.redirect_stderr(io.StringIO()) as err, \
                    self.assertRaises(SystemExit) as error:
                self.cm.main(["spawn", "--harness", harness, "--id", "task", "--cwd", str(self.root), *extra])
            self.assertEqual(error.exception.code, 2)
            self.assertIn(f"choose {needed} for this {harness} agent", err.getvalue())
            self.assertIn("`default`", err.getvalue())
        self.assertIn("opus", "\n".join(self.cm.model_guide("claude")))
        agy_dir = self.root / "agy-cfg"
        agy_dir.mkdir()
        (agy_dir / "settings.json").write_text(json.dumps({"model": "Gemini Neon (High)"}))
        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": str(agy_dir)}):
            guide = "\n".join(self.cm.model_guide("agy"))
            self.assertIn("gemini-helium", guide)
            self.assertIn("gemini-4-neon", guide)
            self.assertIn("Gemini Neon (High)", guide)
        self.cm.REGISTRY.parent.mkdir(parents=True, exist_ok=True)
        self.cm.REGISTRY.write_text("# Sessions\n\n## work\nharness: claude\ntmux_session: work\n")
        self.cm.has_session = lambda name: True
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            self.cm.main(["spawn", "--into", "work", "--label", "api"])
        self.assertIn("choose --model and --effort for this claude agent", err.getvalue())

    def test_default_model_and_effort_leave_the_harness_choice(self):
        a = argparse.Namespace(model="default", effort="high")
        self.cm.choose_model("claude", a)
        self.assertEqual((a.model, a.effort), (None, "high"))
        self.assertNotIn("--model", self.cm.launch_line("claude", "sid", a.model, a.effort))

    def test_rebuild_rejects_declared_agent_command_without_id(self):
        self.cm.REGISTRY.parent.mkdir(parents=True)
        recovery = self.root / "resume.md"
        self.cm.has_session = lambda _: False
        self.cm.tmux = lambda *args, **kw: self.fail("must reject before creating tmux panes")
        for harness in self.cm.AGENTS:
            recovery.write_text(f"# Resume state: task\n\n## window 1: task\n### pane 0\ncwd: {self.root}\n"
                                f"harness: {harness}\ncommand: {harness}\n")
            self.cm.REGISTRY.write_text(f"# Sessions\n\n## task\nharness: {harness}\nresume_state: {recovery}\nshutdown: now\n")
            with self.subTest(harness=harness), contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.cm.main(["rebuild", "task"])
            self.assertIn("command has no session_id", err.getvalue())
            self.assertIsNone(self.cm.Registry.load().entry("task").get("tmux_session"))

    def test_native_session_switch_replaces_registry_identity(self):
        self.cm.REGISTRY.parent.mkdir(parents=True)
        self.cm.REGISTRY.write_text(f"# Sessions\n\n## task\nharness: codex\ntmux_session: task\nresumed_session_id: {OTHER}\n")
        self.cm.pane_rows = lambda target=None: [dict(session="task", window=1, pane=0, pane_id="%1",
            pane_pid=10, tty="t", cwd="/work", title=SID, managed_harness="codex")]
        self.cm.ps_table = lambda: [(10, 1, "t", "codex")]
        self.cm.store_by_pane = lambda _: {}
        self.cm.has_session = lambda _: True
        self.assertEqual(self.cm.record_pane_ids("task"), {"%1": SID})
        self.assertEqual(self.cm.Registry.load().entry("task").get("resumed_session_id"), SID)

    def test_codex_cannot_inherit_worker_id_by_cwd(self):
        self.cm.REGISTRY.parent.mkdir(parents=True)
        self.cm.REGISTRY.write_text(f"# Sessions\n\n## task\nharness: codex\ntmux_session: task\nworker: {SID} cwd=/work\n")
        self.cm.pane_rows = lambda target=None: [dict(session="task", window=1, pane=1, pane_id="%2",
            pane_pid=10, tty="t", cwd="/work", title="codex", managed_harness="codex")]
        self.cm.ps_table = lambda: [(10, 1, "t", "codex")]
        self.cm.store_by_pane = lambda _: {}
        self.assertIsNone(self.cm.inspect_panes("task")[0]["session_id"])

    def test_unresolved_new_title_does_not_reuse_old_registry_id(self):
        self.cm.REGISTRY.parent.mkdir(parents=True)
        self.cm.REGISTRY.write_text(f"# Sessions\n\n## task\nharness: codex\ntmux_session: task\nresumed_session_id: {SID}\n")
        self.cm.pane_rows = lambda target=None: [dict(session="task", window=1, pane=0, pane_id="%1",
            pane_pid=10, tty="t", cwd="/work", title=PREFIX.replace("11111111", "aaaaaaaa"), managed_harness="codex")]
        self.cm.ps_table = lambda: [(10, 1, "t", "codex")]
        self.cm.store_by_pane = lambda _: {}
        self.assertIsNone(self.cm.inspect_panes("task")[0]["session_id"])
        self.cm.has_session = lambda _: True
        self.cm.record_pane_ids("task")
        self.assertIsNone(self.cm.Registry.load().entry("task").get("resumed_session_id"))


class TmuxHarnessTests(test_startup.IsolatedTmuxCase):
    def test_generic_lifecycle_preserves_shell_semantics(self):
        marker = self.root / "marker with spaces"
        command = f"printf '%s' 'a; $literal' > {shlex.quote(str(marker))}; sleep 60"
        self.cm.main(chosen(["spawn", "--id", "generic", "--cwd", str(self.root), "--command", command]))
        self.assertEqual(marker.read_text(), "a; $literal")
        entry = self.cm.Registry.load().entry("generic")
        self.assertEqual(entry.get("harness"), "command")
        self.assertIsNone(entry.get("resumed_session_id"))
        self.cm.main(["pause", "generic", "on"])
        self.cm.main(["pause", "generic", "off"])
        self.cm.main(["shutdown", "generic"])
        marker.unlink()
        self.cm.main(["rebuild", "generic"])
        self.assertEqual(marker.read_text(), "a; $literal")
        pane = self.cm.inspect_panes("generic")[0]
        self.assertEqual(pane["command"], command)
        self.assertEqual(pane["kind"], "cmd")
        self.cm.main(["wrap", "generic"])
        self.assertFalse(self.cm.has_session("generic"))
        self.assertIsNone(self.cm.Registry.load().entry("generic"))

    def test_generic_restart_uses_launch_cwd_after_command_changes_directory(self):
        (self.root / "child").mkdir()
        self.cm.main(chosen(["spawn", "--id", "generic", "--cwd", str(self.root),
                      "--command", "cd child && exec sleep 60"]))
        self.assertEqual(self.cm.pane_rows("generic")[0]["cwd"], str(self.root / "child"))
        self.cm.main(["shutdown", "generic"])
        path = self.cm.Registry.load().entry("generic").get("resume_state")
        self.assertEqual(self.cm.parse_resume_state(Path(path).read_text())["windows"][0]["panes"][0]["cwd"], str(self.root))
        self.cm.main(["rebuild", "generic"])
        self.assertFalse(self.cm.inspect_panes("generic")[0]["dead"])
        self.assertEqual(self.cm.pane_rows("generic")[0]["cwd"], str(self.root / "child"))

    def test_worker_identity_can_be_corrected_without_hooks(self):
        self.spawn()
        self.cm.main(chosen(["spawn", "--into", "work", "--label", "second"]))
        pane = self.cm.inspect_panes("work")[1]
        old_id = pane["session_id"]
        self.cm.store_by_pane = lambda _: {pane["pane_id"]: (old_id, "working")}
        self.cm.main(["identify", "work", "--pane", pane["pane_id"], "--session-id", "corrected-id"])
        self.assertEqual(self.cm.inspect_panes("work")[1]["session_id"], "corrected-id")
        workers = self.cm.Registry.load().entry("work").get_all("worker")
        self.assertEqual(self.cm.worker_records(self.cm.Registry.load().entry("work")),
                         [dict(session_id="corrected-id", harness="pi", cwd=str(self.root), label="second", agent_args="[]")])
        _, missing, panes = self.cm.write_resume_state("work", self.root / "resume.md")
        self.assertFalse(missing)
        self.assertEqual(panes[1]["session_id"], "corrected-id")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.cm.main(["identify", "work", "--pane", "%9999", "--session-id", "wrong"])
        self.assertEqual(self.cm.Registry.load().entry("work").get_all("worker"), workers)

    def test_generic_pane_inside_agent_session(self):
        self.spawn()
        self.cm.main(chosen(["spawn", "--into", "work", "--label", "server", "--command", "sleep 60"]))
        panes = self.cm.inspect_panes("work")
        self.assertEqual([p["kind"] for p in panes], ["pi", "cmd"])
        self.assertEqual(panes[1]["label"], "server")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.cm.main(chosen(["spawn", "--into", "work", "--label", "server", "--command", "sleep 60"]))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.cm.main(["reconcile"])
        self.assertNotIn("mixed", output.getvalue())
        path, missing, _ = self.cm.write_resume_state("work", self.root / "resume.md")
        self.assertFalse(missing)
        self.assertIn("harness: command\nlabel: server", path.read_text())

    def test_codex_identity_and_resume_without_hooks(self):
        codex = self.bin / "codex"
        codex.write_text(f"#!/bin/sh\nprintf '\\033]0;{SID}\\007'\nexec sleep 60\n")
        codex.chmod(0o755)
        self.cm.main(chosen(["spawn", "--harness", "codex", "--id", "code", "--cwd", str(self.root)]))
        self.assertEqual(self.cm.Registry.load().entry("code").get("resumed_session_id"), SID)
        self.cm.main(["shutdown", "code"])
        self.cm.main(["rebuild", "code"])
        pane = self.cm.inspect_panes("code")[0]
        self.assertEqual(pane["session_id"], SID)
        self.assertEqual(pane["kind"], "codex")
        self.assertFalse(pane["dead"])

    def test_codex_without_native_id_is_reported_not_invented(self):
        codex = self.bin / "codex"
        codex.write_text("#!/bin/sh\nexec sleep 60\n")
        codex.chmod(0o755)
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            self.cm.main(chosen(["spawn", "--harness", "codex", "--id", "code", "--cwd", str(self.root)]))
        self.assertIn("session_id=unknown", out.getvalue())
        self.assertIn("not available", err.getvalue())
        self.assertIsNone(self.cm.Registry.load().entry("code").get("resumed_session_id"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            self.cm.main(["shutdown", "code"])
        self.assertEqual(error.exception.code, 2)
        self.assertTrue(self.cm.has_session("code"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            self.cm.main(["identify", "code"])
        self.assertEqual(error.exception.code, 3)

    def test_codex_panes_in_same_cwd_keep_distinct_ids(self):
        codex = self.bin / "codex"
        codex.write_text(f"#!/bin/sh\ncase \"$TMUX_PANE\" in %1) sid={SID};; *) sid={OTHER};; esac\nprintf '\\033]0;%s\\007' \"$sid\"\nexec sleep 60\n")
        codex.chmod(0o755)
        self.cm.main(chosen(["spawn", "--harness", "codex", "--id", "code", "--cwd", str(self.root)]))
        self.cm.main(chosen(["spawn", "--into", "code", "--label", "second"]))
        entry = self.cm.Registry.load().entry("code")
        self.assertEqual(entry.get("resumed_session_id"), SID)
        self.assertEqual(self.cm.worker_records(entry),
                         [dict(session_id=OTHER, harness="codex", cwd=str(self.root), label="second", agent_args="[]")])

    def test_failed_rebuild_preserves_recovery_and_error_output(self):
        script = self.bin / "worker"
        script.write_text("#!/bin/sh\nexec sleep 60\n")
        script.chmod(0o755)
        self.cm.main(chosen(["spawn", "--id", "generic", "--cwd", str(self.root), "--command", str(script)]))
        self.cm.main(["shutdown", "generic"])
        recovery = self.cm.Registry.load().entry("generic").get("resume_state")
        before = Path(recovery).read_text()
        script.write_text("#!/bin/sh\necho 'cannot restart'\nexit 7\n")
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            self.cm.main(["rebuild", "generic"])
        self.assertIn("status 7", err.getvalue())
        self.assertIn("failed rebuild output", err.getvalue())
        self.assertFalse(self.cm.has_session("generic"))
        self.assertEqual(Path(recovery).read_text(), before)
        self.assertIsNotNone(self.cm.Registry.load().entry("generic").get("shutdown"))
        self.assertIn("cannot restart", (self.cm.STATE / "snapshots/generic-rebuild-failed.txt").read_text())

    def test_mixed_agent_spawn_is_allowed(self):
        codex = self.bin / "codex"
        codex.write_text(f"#!/bin/sh\nprintf '\\033]0;{SID}\\007'\nexec sleep 60\n")
        codex.chmod(0o755)
        self.spawn()
        self.cm.main(chosen(["spawn", "--into", "work", "--harness", "codex", "--label", "code"]))
        self.assertEqual([p["kind"] for p in self.cm.inspect_panes("work")], ["pi", "codex"])
        self.assertEqual(self.cm.worker_records(self.cm.Registry.load().entry("work"))[0]["harness"], "codex")

    def test_agy_hook_spawn_shutdown_and_rebuild_replays_model_and_effort(self):
        (self.bin / "tmux").symlink_to(self.tmux_bin)
        amx_bin = shlex.quote(str(Path(self.cm.__file__).resolve()))
        agy = self.bin / "agy"
        agy.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$@" > "$AMX_STATE_DIR/argv-$TMUX_PANE"\n'
            'case " $* " in *" --resume "*) ;; *)\n'
            f'  printf \'{{"hookEventName":"SessionStart","conversationId":"{SID}","cwd":"%s"}}\' "$PWD" | {amx_bin} hook --harness agy >/dev/null\n'
            ';; esac\n'
            'exec sleep 60\n'
        )
        agy.chmod(0o755)
        self.cm.main(["spawn", "--harness", "agy", "--id", "agytask", "--cwd", str(self.root),
                      "--model", "gemini-helium", "--effort", "low"])
        self.assertEqual(self.cm.Registry.load().entry("agytask").get("resumed_session_id"), SID)
        self.cm.main(["shutdown", "agytask"])
        rs_path = Path(self.cm.Registry.load().entry("agytask").get("resume_state"))
        self.assertIn(f"command: agy --model gemini-helium --effort low --resume {SID}", rs_path.read_text())
        self.cm.main(["rebuild", "agytask"])
        pane = self.cm.inspect_panes("agytask")[0]
        self.assertEqual((pane["kind"], pane["session_id"], pane["model"], pane["effort"]),
                         ("agy", SID, "gemini-helium", "low"))
        self.assertFalse(pane["dead"])
        argv = (self.cm.STATE / f"argv-{pane['pane_id']}").read_text().splitlines()
        self.assertEqual(argv, ["--model", "gemini-helium", "--effort", "low", "--resume", SID])

    def test_agy_shared_server_hook_outside_tmux_and_default_agent_args(self):
        cfg = self.root / "amx-config"
        cfg.mkdir()
        (cfg / "agent-args.agy").write_text("# shared server default\n--server\n")
        tmux_shim = self.bin / "tmux"
        tmux_shim.write_text(f'#!/bin/sh\nexec {shlex.quote(self.tmux_bin)} -L {shlex.quote(self.socket)} "$@"\n')
        tmux_shim.chmod(0o755)
        amx_bin = shlex.quote(str(Path(self.cm.__file__).resolve()))
        agy = self.bin / "agy"
        # Simulate shared-server agy: SessionStart fires from the daemon without TMUX/TMUX_PANE.
        agy.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$@" > "$AMX_STATE_DIR/argv-$TMUX_PANE"\n'
            'case " $* " in *" --resume "*) ;; *)\n'
            f'  env -u TMUX -u TMUX_PANE {amx_bin} hook --harness agy >/dev/null <<EOF\n'
            f'{{"hookEventName":"SessionStart","conversationId":"{SID}","cwd":"$PWD"}}\n'
            'EOF\n'
            ';; esac\n'
            'exec sleep 60\n'
        )
        agy.chmod(0o755)
        with patch.object(self.cm, "CONFIG_DIR", cfg):
            self.cm.main(["spawn", "--harness", "agy", "--id", "shared", "--cwd", str(self.root),
                          "--model", "gemini-helium", "--effort", "low"])
        entry = self.cm.Registry.load().entry("shared")
        self.assertEqual(entry.get("resumed_session_id"), SID)
        self.assertEqual(json.loads(entry.get("agent_args")), ["--server"])
        pane = self.cm.inspect_panes("shared")[0]
        self.assertEqual(pane["session_id"], SID)
        # Resolve whoami from outside tmux via ANTIGRAVITY_CONVERSATION_ID (e.g. mobile app turn).
        with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": SID,
                                     "ANTIGRAVITY_ROOT_CONVERSATION_ID": SID}, clear=False):
            env_backup = {k: os.environ.pop(k) for k in ("TMUX", "TMUX_PANE") if k in os.environ}
            try:
                self.assertEqual(self.cm.whoami_pane(), pane["pane_id"])
            finally:
                os.environ.update(env_backup)
        # Checkpoint file was written automatically; test --keep-auto and --defer-commands too.
        self.assertTrue((self.cm.CHECKPOINTS / "shared.md").is_file())
        self.cm.main(["reg", "set", "shared", "auto=true"])
        self.cm.main(["spawn", "--into", "shared", "--label", "dev", "--command", "sleep 60"])
        self.cm.main(["reg", "set", "shared", "auto=true"])
        self.cm.main(["shutdown", "shared", "--keep-auto", "--tag", "auto-stop"])
        self.assertEqual(self.cm.Registry.load().entry("shared").get("auto"), "true")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.cm.main(["rebuild", "--tag", "auto-stop", "--defer-commands"])
        self.assertIn("deferred command", err.getvalue())
        self.assertEqual(self.cm.Registry.load().entry("shared").get("auto"), "true")
        panes = self.cm.inspect_panes("shared")
        self.assertEqual([p["kind"] for p in panes], ["agy", "cmd"])
        self.assertEqual(panes[1]["command"], "sleep 60")

    def test_checkpoint_adopt_recovers_dead_session(self):
        claude = self.bin / "claude"
        claude.write_text("#!/bin/sh\nexec sleep 60\n")
        claude.chmod(0o755)
        self.cm.main(chosen(["spawn", "--harness", "claude", "--id", "work", "--cwd", str(self.root)]))
        self.assertTrue((self.cm.CHECKPOINTS / "work.md").is_file())
        self.cm.tmux("kill-session", "-t", "=work")
        with contextlib.redirect_stdout(io.StringIO()) as rec_out:
            self.cm.main(["reconcile"])
        self.assertIn("amx checkpoint --adopt work", rec_out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.cm.main(["checkpoint", "--adopt"])
        self.assertIsNotNone(self.cm.Registry.load().entry("work").get("resume_state"))
        self.cm.main(["rebuild", "work"])
        self.assertTrue(self.cm.has_session("work"))
