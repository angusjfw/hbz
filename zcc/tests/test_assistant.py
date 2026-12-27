"""The whole thing: real shell, real zcc, and a model that follows rules."""

import json
import subprocess

from harness import BinaryTest, ShellTest

ALLOW = 'directories = "allow"\nother_panes = "deny"\nglobal_history = "allow"'
SHOP = {"package.json": '{"scripts": {"dev": "vite --port 3000"}}', "README.md": "# Shop\n"}


class InTheShell(ShellTest):
    def assistant(self, *rules, context=ALLOW, record="", **options):
        sh = self.shell(fake=False, **options)
        sh.config(context=context, record=record)
        sh.model(*rules)
        return sh

    def test_run_this_app_reads_the_project_first(self):
        sh = self.assistant(
            ("you looked up: read package.json.*vite --port 3000", {"commands": ["npm run dev"]}),
            ("run this app", {"need": [{"read": "package.json"}]}), files=SHOP)
        sh.type("run this app")
        sh.press("toggle")
        sh.line_is("run this app  ⇥ npm run dev")
        self.assertIn("package.json", sh.prompts()[0])

    def test_questions_are_asked_once_and_remembered(self):
        sh = self.assistant(("The line now:\nls", {"commands": ["ls -la"]}), context="", files=SHOP)
        sh.type("ls")
        sh.press("toggle")
        sh.shows("read files in ~/work?")
        sh.type("2")
        sh.shows("read your other tmux panes?")
        sh.type("3")
        sh.shows("search all of your shell history?")
        sh.type("3")
        sh.line_is("ls -la")
        self.assertIn("README.md", sh.prompts()[0])
        sh.press("toggle", "toggle")
        sh.line_is("ls -la")
        listed = sh.zcc("permissions").stdout
        self.assertIn(f"always  dir:{sh.work}", listed)
        self.assertIn("never   other-panes", listed)

    def test_a_question_part_way_through(self):
        sh = self.assistant(
            ("you looked up: read ../other/notes.*port 4000", {"commands": ["curl localhost:4000"]}),
            ("not allowed: the user", {"say": "can't read ../other/notes"}),
            ("The line now:\ncall it", {"need": [{"read": "../other/notes"}]}),
            context='directories = "ask"\nother_panes = "deny"\nglobal_history = "deny"')
        (sh.home / "other").mkdir()
        (sh.home / "other/notes").write_text("port 4000")
        sh.type("call it")
        sh.press("toggle")
        sh.shows("read files in ~/work?")
        sh.type("2")
        sh.shows("read files in ~/other?  ⇥ to answer")
        sh.press("tab")
        sh.shows("[1] just this line")
        sh.type("1")
        sh.line_is("call it  ⇥ curl localhost:4000")
        # Only for that line: the next one asks again.
        sh.press("ctrl-c")
        sh.type("call it")
        sh.press("toggle")
        sh.shows("read files in ~/other?  ⇥ to answer")
        sh.press("tab")
        sh.shows("[1] just this line")
        sh.type("3")
        sh.shows("can't read ../other/notes")

    def test_taking_editing_and_running(self):
        sh = self.assistant(
            (r"took this.*: seq 5\n.*The line now:\nseq 5 \| t\n", {"commands": ["seq 5 | tail -1"]}),
            ("count to five", {"commands": ["seq 5"]}))
        sh.type("count to five")
        sh.press("toggle")
        sh.shows("seq 5")
        sh.press("tab")
        sh.type(" | t")
        sh.line_is("seq 5 | tail -1")
        sh.press("tab", "enter")
        sh.wait(lambda: (sh.state / "history.jsonl").exists(), "the history")
        sh.wait(lambda: sh.lines() == [], "the line file to go")
        [used] = [json.loads(u) for u in (sh.state / "history.jsonl").read_text().splitlines()]
        self.assertEqual((used["typed"], used["ran"], used["status"]), ("seq 5 | t", "seq 5 | tail -1", 0))

    def test_more_suggestions(self):
        sh = self.assistant(("wants different ones", {"commands": ["ls -la", "ls -1"]}),
                            ("The line now:\nls", {"commands": ["ls -la"]}))
        sh.type("ls")
        sh.press("toggle")
        sh.line_is("ls -la")
        sh.press("up")
        sh.line_is("ls -1  2/2")

    def test_after_a_failure_it_knows_what_failed(self):
        sh = self.assistant(("cat nope.txt   # failed, exit status 1.*No such file.*The line now:\nfix",
                             {"commands": ["ls *.txt"]}))
        sh.run("cat nope.txt")
        sh.shows("")
        sh.settle()
        sh.type("fix")
        sh.press("toggle")
        sh.line_is("fix  ⇥ ls *.txt")

    def test_another_pane_can_be_read_once_allowed(self):
        sh = self.assistant(("you looked up: pane %1.*ERROR in basket.ts", {"commands": ["vi basket.ts"]}),
                            ("%1  window", {"need": [{"pane": "%1"}]}),
                            context=ALLOW.replace('"deny"', '"allow"'))
        sh.tmux("split-window", "-d", "echo ERROR in basket.ts; sleep 60")
        sh.wait(lambda: "ERROR in" in sh.tmux("capture-pane", "-p", "-t", "%1"), "the other pane")
        sh.type("open the broken file")
        sh.press("toggle")
        sh.line_is("open the broken file  ⇥ vi basket.ts")

    def test_pane_range_search_and_current_pane_scrollback(self):
        sh = self.assistant(
            ("you looked up: pane this /EARLY-URL.*http://127.0.0.1:9191", {"commands": ["curl http://127.0.0.1:9191"]}),
            ("... lines ", {"need": [{"pane": "this /EARLY-URL"}]}),
            context=ALLOW)
        sh.run("echo 'listening on http://127.0.0.1:9191 EARLY-URL'; seq 1 90")
        sh.wait(lambda: "\n90\n" in sh.screen(), "the scrollback")
        sh.settle()
        sh.type("fetch that url")
        sh.press("toggle")
        sh.line_is("fetch that url  ⇥ curl http://127.0.0.1:9191")

    def test_other_pane_range_and_search(self):
        sh = self.assistant(
            ("you looked up: pane %1:1-3.*1: HEADER-LINE", {"commands": ["echo header"]}),
            ("you looked up: pane %1 /DEEP-ERR.*DEEP-ERR-42", {"need": [{"pane": "%1:1-3"}]}),
            ("%1  window", {"need": [{"pane": "%1 /DEEP-ERR"}]}),
            context=ALLOW.replace('"deny"', '"allow"'))
        sh.tmux("split-window", "-d", "echo HEADER-LINE; seq 1 40; echo DEEP-ERR-42; seq 41 120; sleep 60")
        sh.wait(lambda: "120" in sh.tmux("capture-pane", "-p", "-t", "%1"), "the other pane")
        sh.type("check it")
        sh.press("toggle")
        sh.line_is("check it  ⇥ echo header")

    def test_a_failing_model_leaves_the_line_usable(self):
        sh = self.assistant()
        sh.config('[providers.x]\nkind = "command"\nargv = ["false"]', model="x/m", context=ALLOW)
        sh.type("echo fine")
        sh.press("toggle")
        sh.shows("`false` failed")
        sh.press("enter")
        sh.wait(lambda: "\nfine" in sh.screen(), "the output")


class Learning(BinaryTest):
    NOTE = {"note": "Use fd, not find.", "scope": "everywhere", "replaces": None}

    def corrected(self, home, line, typed, ran):
        home.suggest(typed, line)
        home.finish(ran, line)

    def test_a_correction_made_twice_becomes_a_note_that_is_used(self):
        home = self.home()
        home.model(("You keep short notes", self.NOTE), ("Use fd, not find.*The line now", {"commands": ["fd -e py"]}),
                   ("rust", {"commands": ["find . -name '*.rs'"]}), ("python", {"commands": ["find . -name '*.py'"]}))
        self.corrected(home, "1-1-1", "rust files", "fd -e rs")
        self.assertEqual(home.zcc("notes").stdout, "no notes\n")
        self.corrected(home, "1-1-2", "python files", "fd -e py")
        listed = home.zcc("notes").stdout
        self.assertIn("1  Use fd, not find.", listed)
        self.assertIn("learned: ran `fd -e py`", listed)
        self.assertEqual(home.suggest("python files", "1-1-3"), ["ok", "fd -e py"])
        self.assertEqual(home.zcc("notes", "rm", "1").returncode, 0)
        self.assertEqual(home.suggest("python files", "1-1-4"), ["ok", "find . -name '*.py'"])

    def test_nothing_is_learned_from_failures_or_when_off(self):
        for record, status in [("", 1), ("notes = false", 0)]:
            with self.subTest(record=record, status=status):
                home = self.home()
                home.config(record=record)
                home.model(("You keep short notes", self.NOTE), ("files", {"commands": ["find ."]}))
                for i in range(3):
                    home.suggest("files", f"1-1-{i}")
                    home.finish("fd", f"1-1-{i}", status=status)
                self.assertEqual(home.zcc("notes").stdout, "no notes\n")

    def test_a_note_for_this_project_stays_here(self):
        home = self.home()
        home.zcc("notes", "add", "--here", "staging is on port 5433")
        home.zcc("notes", "add", "prefer long options")
        home.model((".", {"commands": ["x"]}))
        home.suggest("a")
        elsewhere = home.home / "elsewhere"
        elsewhere.mkdir()
        home.suggest("a", "1-1-2", cwd=elsewhere)
        here, there = home.prompts()
        self.assertIn("5433", here)
        self.assertNotIn("5433", there)
        self.assertIn("prefer long options", there)


class Lookups(BinaryTest):
    def test_only_what_is_asked_for_is_read(self):
        home = self.home(files={"a.txt": "ALPHA", "b.txt": "BETA"})
        home.model(("ALPHA", {"commands": ["cat a.txt"]}), (".", {"need": [{"read": "a.txt"}]}))
        self.assertEqual(home.suggest("show it"), ["ok", "cat a.txt"])
        self.assertNotIn("BETA", "".join(home.prompts()))

    def test_it_has_to_answer_in_the_end(self):
        home = self.home()
        home.model((".", {"need": [{"list": "."}]}))
        self.assertEqual(home.suggest("x")[0], "say")
        self.assertEqual(len(home.prompts()), 4)
        self.assertIn("No more lookups", home.prompts()[-1])

    def test_history_is_searched_not_sent(self):
        home = self.home('directories = "deny"\nglobal_history = "allow"',
                         history=["docker run -p 80:80 web", "make cake", "docker ps"])
        home.model(("docker run -p 80:80 web.*The line now", {"commands": ["docker run -p 80:80 web"]}))
        self.assertEqual(home.suggest("the docker run for web"), ["ok", "docker run -p 80:80 web"])
        self.assertNotIn("make cake", home.prompts()[0])

    def test_a_worktree_is_part_of_its_repository(self):
        home = self.home("")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"], ["worktree", "add", "-q", "../tree"]):
            subprocess.run([*git, *args], cwd=home.work, env=home.env, check=True)
        (home.home / "tree/in-the-tree").write_text("")
        home.zcc("permissions", "set", "dir:.", "always")
        home.model((".", {"commands": ["x"]}))
        home.suggest("a", cwd=home.home / "tree")
        self.assertIn("in-the-tree", home.prompts()[0])

    def test_read_supports_line_ranges_and_literal_colons(self):
        big = "".join(f"row-{i:03d} " + "x" * 40 + "\n" for i in range(1, 281))
        home = self.home(files={"big.txt": big, "note:10": "LITERAL-COLON\n"})
        home.model(
            ("250: row-250", {"commands": ["echo found-250"]}),
            ("you looked up: read big.txt.*of 280", {"need": [{"read": "big.txt:250-255"}]}),
            ("colon", {"need": [{"read": "note:10"}]}),
            ("big", {"need": [{"read": "big.txt"}]}),
        )
        self.assertEqual(home.suggest("find big"), ["ok", "echo found-250"])
        home.model(("1: LITERAL-COLON", {"commands": ["cat note:10"]}), (".", {"need": [{"read": "note:10"}]}))
        self.assertEqual(home.suggest("read colon", "1-1-2"), ["ok", "cat note:10"])

    def test_grep_searches_content_across_files(self):
        home = self.home(files={"docs/db.md": "use PORT=5499 for tests\n", "src/a.txt": "other\n"})
        home.model(
            ("db.md:1: use PORT=5499", {"commands": ["echo 5499"]}),
            ("scoped", {"need": [{"grep": "5499 docs"}]}),
            ("parts", {"need": [{"grep": {"pattern": "5499", "path": "docs"}}]}),
            (".", {"need": [{"grep": "5499"}]}),
        )
        self.assertEqual(home.suggest("port"), ["ok", "echo 5499"])
        self.assertEqual(home.suggest("scoped", "1-1-2"), ["ok", "echo 5499"])
        self.assertEqual(home.suggest("parts", "1-1-3"), ["ok", "echo 5499"])

    def test_history_lookup_reports_more_matches(self):
        hist = [f"kubectl get pod-{i}" for i in range(30)]
        home = self.home('directories = "deny"\nglobal_history = "allow"', history=hist)
        home.model(
            ("... and 5 more matches", {"commands": ["kubectl get pods"]}),
            (".", {"need": [{"history": "kubectl"}]}),
        )
        self.assertEqual(home.suggest("k8s"), ["ok", "kubectl get pods"])


class Replies(BinaryTest):
    def test_suggestions_that_would_mislead_are_dropped(self):
        home = self.home()
        home.model((".", {"commands": ["ls \u202egpj.x", "ls\nrm x", "\u001b[2Kls", "curl -H <secret-1>", "ls -l", "ls -l", "ls"]}))
        self.assertEqual(home.suggest("ls"), ["ok", "ls -l"])

    def test_a_reply_that_makes_no_sense(self):
        home = self.home()
        home.model((".", "I would be happy to help!"))
        self.assertEqual(home.suggest("ls"), ["err", "the model's reply made no sense"])

    def test_deep_and_background_refine_use_deep_model_and_deduplicate(self):
        home = self.home(files={"package.json": '{"scripts": {"start:local": "vite"}}'})
        home.config(deep="fake/deep-model")
        home.model(
            ("you looked up: read package.json", {"commands": ["npm run start:local", "npm run dev"]}),
            ("npm run dev", {"commands": ["npm run dev"]}),
            ("run this app", {"commands": ["npm run dev"]}),
        )
        # Fast suggestion returns npm run dev.
        self.assertEqual(home.suggest("run this app"), ["ok", "npm run dev"])
        # Background refine uses models.deep, solves fresh (no fast guess in prompt), and drops duplicates.
        home.model(
            ("you looked up: read package.json", {"commands": ["npm run dev", "npm run start:local"]}),
            ("run this app", {"need": [{"read": "package.json"}]}),
        )
        self.assertEqual(home.suggest("run this app", deep="1", refine="1"), ["ok", "npm run start:local"])
        # The refine prompt didn't anchor on the fast model's guess for the same buffer.
        self.assertNotIn("you suggested: npm run dev", home.prompts()[1])
        # Verify the logged calls used fake/m first and fake/deep-model for refine.
        home.finish("npm run start:local")
        calls = json.loads((home.state / "log.jsonl").read_text().splitlines()[-1])["calls"]
        self.assertEqual([c["model"] for c in calls], ["fake/m", "fake/deep-model", "fake/deep-model"])
