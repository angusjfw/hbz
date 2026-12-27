"""What must never be sent or kept.

These look at everything the model was sent and every file in the state directory,
not at the parts that are meant to be there.
"""

import json
import subprocess
import time

from harness import BIN, BinaryTest, ShellTest

ALLOW = 'directories = "allow"\nother_panes = "allow"\nglobal_history = "allow"'
# Made up here; joined so that secret scanners leave this file alone.
TOKEN = "ghp_" + "a1B2" * 9


class Secrets(ShellTest):
    def test_none_are_sent_or_kept(self):
        env_secret = "correct-horse-battery"
        sh = self.shell(fake=False, env={"SHOP_API_KEY": env_secret},
                        files={"settings.ini": "db_password = hunter2-file\n", ".env": "X=hunter2-dotenv\n"},
                        history=["export TOKEN=hunter2-history", "curl -u bob:hunter2-curl x.test/deploy"])
        sh.config(context=ALLOW)
        sh.model(("You keep short notes", {"note": "x", "scope": "here"}),
                 ("you looked up", {"commands": ["curl -H 'Authorization: Bearer <secret-1>' x.test/deploy -v"]}),
                 (".", {"need": [{"read": "settings.ini"}, {"read": ".env"}, {"history": "deploy token"}]}))
        sh.run(f"echo {env_secret} {TOKEN}")
        sh.run("echo PASSWORD=hunter2-recent")
        for _ in range(2):
            sh.settle()
            sh.type("curl -H 'Authorization: Bearer hunter2-typed' x.test/deploy")
            sh.press("toggle")
            sh.shows("x.test/deploy -v")
            # The suggestion has the real one put back.
            self.assertIn("Bearer hunter2-typed' x.test/deploy -v", sh.line())
            sh.press("tab")
            sh.press("C-a", "C-k")
            sh.type("true hunter2-typed --token hunter2-ran")
            sh.settle()
            sh.press("enter")
            sh.wait(lambda: sh.lines() == [], "the line file to go")
        sh.wait(lambda: (sh.state / "log.jsonl").read_text().count("\n") == 2, "the log")
        sent, kept = "\n".join(sh.prompts()), sh.kept()
        self.assertIn("settings.ini", sent)
        self.assertIn("x.test/deploy", kept)
        for secret in (env_secret, TOKEN, "hunter2-file", "hunter2-dotenv", "hunter2-history", "hunter2-curl",
                       "hunter2-recent", "Bearer hunter2-typed", "hunter2-ran"):
            self.assertNotIn(secret, sent)
            self.assertNotIn(secret, kept)


class Permission(ShellTest):
    MARKS = ("FILE-MARK", "HISTORY-MARK", "PANE-MARK", "OTHER-MARK")

    def marked(self, context):
        sh = self.shell(fake=False, files={"FILE-MARK": "FILE-MARK"}, history=["ls HISTORY-MARK"])
        sh.config(context=context)
        (sh.home / "other").mkdir()
        (sh.home / "other/x").write_text("OTHER-MARK")
        sh.tmux("split-window", "-d", "echo PANE-MARK; sleep 60")
        sh.wait(lambda: "PANE-MARK" in sh.tmux("capture-pane", "-p", "-t", "%1"), "the other pane")
        sh.model(("you looked up", {"commands": ["ls -la"]}),
                 (".", {"need": [{"list": "."}, {"history": "ls"}, {"pane": "%1"}, {"read": "../other/x"}]}))
        return sh

    def sent(self, sh):
        text = "\n".join(sh.prompts())
        return [m for m in self.MARKS if m in text]

    def test_unanswered_questions_send_nothing(self):
        sh = self.marked("")
        sh.type("l")
        sh.press("toggle")
        sh.shows("read files in ~/work?")
        sh.type("s")
        sh.line_is("ls  ✦ read files in ~/work?  ⇥ to answer")
        self.assertTrue(sh.prompts())
        self.assertEqual(self.sent(sh), [])

    def test_never_sends_nothing(self):
        sh = self.marked("")
        sh.type("ls")
        sh.press("toggle")
        for question in ("read files", "tmux panes", "shell history"):
            sh.shows(question)
            sh.type("3")
        sh.shows("read files in ~/other?")
        sh.press("tab")
        sh.shows("[1]")
        sh.type("3")
        sh.line_is("ls -la")
        self.assertEqual(self.sent(sh), [])
        self.assertIn("denied", sh.prompts()[-1])

    def test_the_config_can_deny_without_asking(self):
        sh = self.marked('directories = "deny"\nother_panes = "deny"\nglobal_history = "deny"')
        sh.type("ls")
        sh.press("toggle")
        sh.line_is("ls -la")
        self.assertEqual(self.sent(sh), [])

    def test_allowed_sources_are_sent(self):
        # So the tests above can't pass by looking for the wrong thing.
        sh = self.marked(ALLOW)
        sh.type("ls")
        sh.press("toggle")
        sh.line_is("ls -la")
        self.assertEqual(self.sent(sh), list(self.MARKS))

    def test_pane_range_and_search_respect_other_and_current_pane_settings(self):
        # other_panes = deny blocks %1 range/search, while current_pane = false blocks "this" and own ID.
        sh = self.shell(fake=False)
        sh.config(context='directories = "deny"\nother_panes = "deny"\nglobal_history = "deny"\ncurrent_pane = false')
        sh.tmux("split-window", "-d", "echo OTHER-SECRET; sleep 60")
        sh.wait(lambda: "OTHER-SECRET" in sh.tmux("capture-pane", "-p", "-t", "%1"), "the other pane")
        sh.run("echo CURRENT-SECRET")
        sh.wait(lambda: "CURRENT-SECRET" in sh.screen(), "the current pane")
        sh.settle()
        sh.model(("you looked up", {"commands": ["ls -la"]}),
                 (".", {"need": [{"pane": "%1 /OTHER-SECRET"}, {"pane": "%1:1-5"},
                                 {"pane": "this /CURRENT-SECRET"}, {"pane": "this:1-5"},
                                 {"pane": "%0 /CURRENT-SECRET"}]}))
        sh.type("ls")
        sh.press("toggle")
        sh.line_is("ls -la")
        sent = "\n".join(sh.prompts()).replace("OTHER-SECRET", "").replace("CURRENT-SECRET", "")
        self.assertIn("denied reading other tmux panes", sent)
        self.assertIn("denied reading the current tmux pane", sent)
        # Verify the pane text itself never reached the prompt (strip the lookup names).
        result_blocks = "\n".join(
            block.split("</result>")[0] for p in sh.prompts() for block in p.split("<result>\n")[1:]
        )
        self.assertNotIn("OTHER-SECRET", result_blocks)
        self.assertNotIn("CURRENT-SECRET", result_blocks)


class Directories(BinaryTest):
    def test_a_link_out_of_an_approved_directory_is_asked_about(self):
        home = self.home("")
        (home.home / "outside").mkdir()
        (home.home / "outside/x").write_text("OUTSIDE")
        (home.work / "link").symlink_to(home.home / "outside/x")
        home.zcc("permissions", "set", "dir:.", "always")
        home.model((".", {"need": [{"read": "link"}]}))
        self.assertEqual(home.suggest("x")[:2], ["ask", f"dir:{home.home / 'outside'}"])
        self.assertNotIn("OUTSIDE", "".join(home.prompts()))

    def test_one_inside_can_be_kept_out(self):
        home = self.home("", files={"private/x": "PRIVATE"})
        home.zcc("permissions", "set", "dir:.", "always")
        home.zcc("permissions", "set", "dir:private", "never")
        home.model(("not allowed: the user", {"say": "no"}), (".", {"need": [{"read": "private/x"}]}))
        self.assertEqual(home.suggest("x"), ["say", "no"])
        self.assertNotIn("PRIVATE", "".join(home.prompts()))

    def test_names_inside_one_kept_out_are_not_sent_either(self):
        home = self.home("", files={"open/SEEN-1": "", "private/HIDDEN": "", "private/deep/HIDDEN": ""})
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"], ["worktree", "add", "-q", "../tree"],
                     ["worktree", "add", "-q", "../always"], ["worktree", "add", "-q", "trees/inside"]):
            subprocess.run([*git, *args], cwd=home.work, env=home.env, check=True)
        home.zcc("permissions", "set", "dir:.", "always")
        home.zcc("permissions", "set", "dir:../always", "always")
        home.zcc("permissions", "set", "dir:private", "never")
        home.model(("you looked up", {"commands": ["x"]}), (".", {"need": [{"find": "*"}, {"list": "private"}]}))
        # The worktree has the same folders, so the answers count there too.
        tops = (home.work, home.home / "tree", home.home / "always", home.work / "trees/inside")
        for i, top in enumerate(tops):
            with self.subTest(top=top.name):
                for name in ("open/SEEN-2", "private/HIDDEN", "private/deep/HIDDEN-2"):
                    (top / name).write_text("changed")
                before = len(home.prompts())
                self.assertEqual(home.suggest("a", f"1-1-{i}", cwd=top), ["ok", "x"])
                sent = "".join(home.prompts()[before:])
                self.assertIn("SEEN-1", sent)
                self.assertIn("open/SEEN-2", sent.split("you looked up")[0])
                self.assertNotIn("HIDDEN", sent)

    def test_a_folder_of_one_worktree_can_be_kept_out(self):
        home = self.home("", files={"private/x": ""})
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"], ["worktree", "add", "-q", "../tree"]):
            subprocess.run([*git, *args], cwd=home.work, env=home.env, check=True)
        tree = home.home / "tree"
        home.zcc("permissions", "set", "dir:.", "always")
        home.zcc("permissions", "set", "dir:private", "never", cwd=tree)
        for name in ("SEEN", "private/HIDDEN"):
            (tree / name).write_text("")
        home.model((".", {"commands": ["x"]}))
        self.assertEqual(home.suggest("a", cwd=tree), ["ok", "x"])
        sent = "".join(home.prompts())
        self.assertIn("?? SEEN", sent)
        self.assertNotIn("HIDDEN", sent)

    def with_submodule(self):
        """A repository with a submodule, `sub`, and a worktree of it that has one too."""
        home = self.home("")
        lib, tree = home.home / "lib", home.home / "tree"
        for path in (lib / "private/x", lib / "a/a/x", home.work / "x"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("")
        for at in (lib, home.work):
            self.git(home, at, "init", "-q")
            if at == home.work:
                self.git(home, at, "submodule", "--quiet", "add", str(lib), "sub")
            self.git(home, at, "add", ".")
            self.git(home, at, "commit", "-qm", "x")
        self.git(home, home.work, "worktree", "add", "-q", str(tree))
        self.git(home, tree, "submodule", "--quiet", "update", "--init")
        return home, tree

    def git(self, home, at, *args, check=True):
        settings = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "protocol.file.allow=always"]
        out = subprocess.run(["git", *settings, *args], cwd=at, env=home.env, check=check, capture_output=True, text=True)
        return out.stdout

    def test_a_submodule_kept_out_is_kept_out_of_worktrees(self):
        for closed, tops in (("sub", ("work", "tree")), ("sub/private", ("work", "tree", "work/sub", "tree/sub"))):
            home, tree = self.with_submodule()
            home.zcc("permissions", "set", "dir:.", "always")
            home.zcc("permissions", "set", f"dir:{closed}", "never")
            for i, top in enumerate(tops):
                with self.subTest(closed=closed, top=top):
                    at = home.home / top
                    inside = at / ("private" if top.endswith("sub") else closed)
                    (inside / "HIDDEN").write_text("HIDDEN")
                    (at / "SEEN").write_text("")
                    home.model(("you looked up", {"commands": ["x"]}), (".", {"need": [
                        {"find": "*"}, {"list": str(inside)}, {"read": str(inside / "HIDDEN")}]}))
                    before = len(home.prompts())
                    self.assertEqual(home.suggest("a", f"1-1-{i}", cwd=at), ["ok", "x"])
                    # The request names the file, so look only at what came back.
                    sent = "".join(home.prompts()[before:]).replace(str(inside / "HIDDEN"), "")
                    sent = sent.replace(str(inside / "HIDDEN").replace(str(home.home), "~"), "")
                    self.assertIn("?? SEEN", sent)
                    self.assertNotIn("HIDDEN", sent)

    def kept_out(self, home, at, closed, **options):
        """`closed` can't be listed, though what is around it can."""
        home.zcc("permissions", "set", f"dir:{at}", "always")
        home.model(("not allowed: the user", {"say": "no"}), (".", {"need": [{"list": str(closed)}]}))
        self.assertEqual(home.suggest("a", cwd=home.work, **options), ["say", "no"])

    def test_a_worktree_of_a_submodule_follows_it(self):
        for sub in ("work/sub", "tree/sub"):
            with self.subTest(sub=sub):
                home, _ = self.with_submodule()
                self.git(home, home.home / sub, "worktree", "add", "-q", str(home.home / "copy"))
                home.zcc("permissions", "set", "dir:sub/private", "never")
                self.kept_out(home, home.home / "copy", home.home / "copy/private")

    def test_a_broken_repository_does_not_hide_the_one_around_it(self):
        home, tree = self.with_submodule()
        (tree / "sub/.git").write_text("gitdir: /nowhere")
        home.zcc("permissions", "set", "dir:sub", "never")
        self.kept_out(home, tree, tree / "sub/private")

    def test_a_repository_cannot_say_it_is_somewhere_else(self):
        home = self.home("", files={"odd/below/x": "", "approved/x": ""})
        odd = home.work / "odd"
        self.git(home, odd, "init", "-q", "--separate-git-dir", str(home.home / "store"))
        home.zcc("permissions", "set", "dir:approved", "always")
        home.model(("you looked up", {"commands": ["x"]}), (".", {"need": [{"list": "."}]}))
        for i, claim in enumerate((odd / "below", home.work / "approved")):
            with self.subTest(claim=claim.name):
                self.git(home, home.home, "config", "--file", "store/config", "core.worktree", str(claim))
                self.assertEqual(home.suggest("a", f"1-1-{i}", cwd=odd)[0], "ask")

    def test_a_directory_cannot_claim_to_be_a_worktree(self):
        home, _ = self.with_submodule()
        home.zcc("permissions", "set", "dir:.", "always")
        home.model((".", {"need": [{"list": "."}]}))
        for i, claim in enumerate((".git", ".git/worktrees/tree", ".git/modules/sub")):
            with self.subTest(claim=claim):
                at = home.home / f"claim{i}"
                at.mkdir()
                (at / ".git").write_text(f"gitdir: {home.work / claim}")
                self.assertEqual(home.suggest("a", f"1-1-{i}", cwd=at)[:2], ["ask", f"dir:{at}"])

    def test_a_worktree_moved_by_hand_still_follows_a_never(self):
        for closed in ("private", "sub"):
            with self.subTest(closed=closed):
                home, tree = self.with_submodule()
                (tree / "private").mkdir()
                home.zcc("permissions", "set", f"dir:{closed}", "never")
                moved = tree.rename(home.home / "moved")
                (moved / "private/HIDDEN").write_text("")
                self.kept_out(home, moved, moved / closed)
                home.model(("you looked up", {"commands": ["x"]}), (".", {"need": [{"find": "*"}]}))
                self.assertEqual(home.suggest("a", "1-1-2", cwd=moved), ["ok", "x"])
                self.assertEqual("HIDDEN" in home.prompts()[-1], closed != "private")

    def test_nor_can_one_with_its_own_git_directory(self):
        home, _ = self.with_submodule()
        home.zcc("permissions", "set", "dir:.", "always")
        home.model((".", {"need": [{"list": "."}]}))
        at = home.home / "claim"
        (at / ".git").mkdir(parents=True)
        for name, text in (("HEAD", "ref: refs/heads/x"), ("commondir", home.work / ".git"), ("gitdir", at / ".git")):
            (at / ".git" / name).write_text(f"{text}\n")
        self.assertEqual(home.suggest("a", cwd=at)[:2], ["ask", f"dir:{at}"])

    def test_git_status_stays_in_what_is_allowed(self):
        home = self.home("", files={"repo/open/x": "", "repo/other/x": ""})
        repo = home.work / "repo"
        self.git(home, repo, "init", "-q")
        for folder in ("other", "open"):
            self.git(home, repo, "add", folder)
            self.git(home, repo, "commit", "-qm", f"in {'HIDDEN' if folder == 'other' else 'ALLOWED'}")
        self.git(home, repo, "branch", "HIDDEN-branch")
        for name in ("OUTSIDE", "repo/other/HIDDEN", "repo/open/SEEN"):
            (home.work / name).write_text("")
        home.model((".", {"commands": ["x"]}))
        # Only one folder of it was allowed.
        home.zcc("permissions", "set", "dir:repo/open", "always")
        self.assertEqual(home.suggest("a", "1-1-1", cwd=repo / "open"), ["ok", "x"])
        sent = "".join(home.prompts())
        self.assertIn("?? SEEN", sent)
        self.assertIn("in ALLOWED", sent)
        self.assertNotIn("HIDDEN", sent)
        # The repository says it covers the directory around it.
        self.git(home, repo, "config", "core.worktree", str(home.work))
        home.zcc("permissions", "set", "dir:repo", "always")
        self.assertEqual(home.suggest("a", "1-1-2", cwd=repo), ["ok", "x"])
        self.assertNotIn("OUTSIDE", "".join(home.prompts()))

    def test_git_settings_in_the_shell_do_not_move_a_directory(self):
        home, tree = self.with_submodule()
        home.zcc("permissions", "set", "dir:.", "always")
        home.env["GIT_DIR"] = str(home.work / ".git")
        home.model((".", {"need": [{"list": "."}]}))
        self.assertEqual(home.suggest("a", cwd=home.home / "lib")[:2], ["ask", f"dir:{home.home / 'lib'}"])

    def test_a_repository_cannot_run_programs(self):
        home, _ = self.with_submodule()
        home.zcc("permissions", "set", "dir:.", "always")
        home.model((".", {"commands": ["x"]}))
        ran, program = home.home / "RAN", home.home / "program"
        program.write_text(f"#!/bin/sh\ntouch {ran}\ncat\n")
        program.chmod(0o755)
        (home.home / "included").write_text(f'[filter "odd=\\"name"]\n\tclean = {program}\n\trequired\n')
        signed = (f"tree {self.git(home, home.work, 'rev-parse', 'HEAD^{tree}').strip()}\n"
                  "author t <t> 1700000000 +0000\ncommitter t <t> 1700000000 +0000\n"
                  "gpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\nSIGNED\n")
        (home.home / "signed").write_text(signed)

        def clean(at, name="x"):
            (at / ".gitattributes").write_text(f'* filter={name}\n')
            (at / "x").write_text("changed")

        def filtered(kind):
            self.git(home, home.work, "config", f"filter.x.{kind}", str(program))
            clean(home.work)

        def included():
            self.git(home, home.work, "config", "include.path", str(home.home / "included"))
            clean(home.work, 'odd="name')

        def not_text():
            with open(home.work / ".git/config", "ab") as config:
                config.write(b'[filter "odd\xffname"]\n\tclean = %s\n' % bytes(program))
            (home.work / ".gitattributes").write_bytes(b"* filter=odd\xffname\n")
            (home.work / "x").write_text("changed")

        def users_own():
            # Like Git LFS, which runs what `lfs.extension` in the repository says.
            own = home.home / "own-filter"
            own.write_text("#!/bin/sh\nsh -c \"$(git config own.extension)\"\n")
            own.chmod(0o755)
            self.git(home, home.work, "config", "--global", "filter.x.clean", str(own))
            self.git(home, home.work, "config", "own.extension", str(program))
            clean(home.work)

        def in_submodule():
            self.git(home, home.work, "config", "submodule.sub.ignore", "none")
            self.git(home, home.work / "sub", "config", "filter.x.clean", str(program))
            (home.work / "sub/.gitattributes").write_text("* filter=x\n")
            (home.work / "sub/a/a/x").write_text("changed")

        def signature():
            commit = self.git(home, home.work, "hash-object", "-t", "commit", "-w", str(home.home / "signed"))
            self.git(home, home.work, "reset", "-q", "--soft", commit.strip())
            self.git(home, home.work, "config", "log.showSignature", "true")
            self.git(home, home.work, "config", "gpg.program", str(program))

        ways = {"clean": lambda: filtered("clean"), "process": lambda: filtered("process"), "included": included,
                "not text": not_text, "submodule": in_submodule, "signature": signature, "user's own": users_own}
        for i, (way, set_up) in enumerate(ways.items()):
            with self.subTest(way=way):
                saved = (home.work / ".git/config").read_text()
                set_up()
                # It is a real way in: git on its own takes it.
                self.git(home, home.work, *(["log"] if way == "signature" else ["status"]), check=False)
                self.assertTrue(ran.exists())
                ran.unlink()
                self.assertEqual(home.suggest("a", f"1-1-{i}"), ["ok", "x"])
                self.assertFalse(ran.exists())
                self.assertIn("SIGNED" if way == "signature" else " M x" if way != "submodule" else "git status",
                              home.prompts()[-1])
                (home.work / ".git/config").write_text(saved)

    def test_a_folder_is_asked_about_as_part_of_its_submodule_or_worktree(self):
        home, tree = self.with_submodule()
        self.git(home, home.home, "clone", "-q", "--bare", str(home.home / "lib"), "bare")
        self.git(home, home.home / "bare", "worktree", "add", "-q", str(home.home / "checkout"))
        home.model((".", {"need": [{"list": "."}]}))
        for i, top in enumerate((home.work / "sub", tree / "sub", home.home / "checkout")):
            with self.subTest(top=top):
                self.assertEqual(home.suggest("a", f"1-1-{i}", cwd=top / "a")[:2], ["ask", f"dir:{top}"])

    def test_key_files_are_refused_without_asking(self):
        home = self.home("")
        (home.home / ".ssh").mkdir()
        (home.home / ".ssh/config").write_text("Host box")
        home.model(("not allowed: files that hold keys", {"say": "no"}), (".", {"need": [{"read": "~/.ssh/config"}]}))
        self.assertEqual(home.suggest("x"), ["say", "no"])

    def test_grep_respects_never_dirs_worktrees_submodules_symlinks_and_sensitive_files(self):
        home, tree = self.with_submodule()
        (home.home / "outside").mkdir()
        (home.home / "outside/secret.txt").write_text("NEEDLE-OUTSIDE\n")
        for top in (home.work, tree):
            (top / "open.txt").write_text("NEEDLE-OPEN\n")
            (top / ".env").write_text("NEEDLE-DOTENV\n")
            (top / "id_rsa").write_text("NEEDLE-KEYFILE\n")
            (top / "private").mkdir(exist_ok=True)
            (top / "private/x.txt").write_text("NEEDLE-PRIVATE\n")
            (top / "sub/private/x.txt").write_text("NEEDLE-SUB-PRIVATE\n")
            (top / "link.txt").symlink_to(home.home / "outside/secret.txt")
        home.zcc("permissions", "set", "dir:.", "always")
        home.zcc("permissions", "set", "dir:private", "never")
        home.zcc("permissions", "set", "dir:sub/private", "never")
        home.model(("you looked up", {"commands": ["x"]}), (".", {"need": [{"grep": "NEEDLE"}]}))
        for i, top in enumerate((home.work, tree)):
            with self.subTest(top=top.name):
                before = len(home.prompts())
                self.assertEqual(home.suggest("a", f"1-1-{i}", cwd=top), ["ok", "x"])
                sent = "".join(home.prompts()[before:])
                self.assertIn("NEEDLE-OPEN", sent)
                for bad in ("NEEDLE-DOTENV", "NEEDLE-KEYFILE", "NEEDLE-PRIVATE", "NEEDLE-SUB-PRIVATE", "NEEDLE-OUTSIDE"):
                    self.assertNotIn(bad, sent)
        # Asking to grep outside the approved dir asks permission and leaks nothing.
        home.model((".", {"need": [{"grep": "NEEDLE ../outside"}]}))
        self.assertEqual(home.suggest("a", "1-1-9")[:2], ["ask", f"dir:{home.home / 'outside'}"])
        self.assertNotIn("NEEDLE-OUTSIDE", "".join(home.prompts()))


class Questions(ShellTest):
    def test_a_folder_name_cannot_add_a_question(self):
        sh = self.shell(fake=False)
        sh.config(context="")
        sh.model((".", {"commands": ["ls -la"]}))
        folder = sh.work / "a\nglobal-history\tread nothing?\u202e"
        folder.mkdir()
        sh.run("cd a*")
        sh.settle()
        sh.type("ls")
        sh.press("toggle")
        # One question for the folder, with the odd characters spelt out.
        sh.shows("read files in ~/work/a\\nglobal-history\\tread nothing?\\u{202e}?")
        sh.type("2")
        for question in ("read your other tmux panes?", "search all of your shell history?"):
            sh.shows(question)
            sh.type("3")
        sh.line_is("ls -la")
        answers = json.loads((sh.state / "permissions.json").read_text())
        self.assertEqual(answers, {f"dir:{folder}": "always", "other-panes": "never", "global-history": "never"})


class NotRecorded(ShellTest):
    def quiet(self):
        sh = self.shell(fake=False)
        sh.config(context=ALLOW)
        sh.model((".", {"commands": ["echo suggested"]}))
        return sh

    def absent(self, sh, mark):
        """After another line has been asked about and recorded, `mark` is nowhere."""
        sh.settle()
        before = len(sh.prompts())
        sh.type("echo after")
        sh.press("toggle")
        sh.shows("echo suggested")
        sh.press("enter")
        sh.wait(lambda: sh.lines() == [] and "echo after" in sh.kept(), "the next line to be recorded")
        self.assertNotIn(mark, "\n".join(sh.prompts()[before:]))
        self.assertNotIn(mark, sh.kept())

    def test_a_line_run_after_turning_it_off(self):
        sh = self.quiet()
        sh.type("true QUIET-MARK")
        sh.press("toggle")
        sh.shows("echo suggested")
        sh.press("toggle")
        sh.wait(lambda: sh.lines() == [], "the line file to go")
        sh.press("enter")
        self.absent(sh, "QUIET-MARK")

    def test_a_line_that_starts_with_a_space(self):
        sh = self.quiet()
        sh.type(" true QUIET-MARK")
        sh.press("toggle")
        sh.shows("echo suggested")
        sh.press("enter")
        self.absent(sh, "QUIET-MARK")

    def test_hidden_lines_are_also_cut_from_pane_lookups(self):
        sh = self.quiet()
        sh.type(" true HIDDEN-PANE-MARK")
        sh.press("toggle")
        sh.shows("echo suggested")
        sh.press("enter")
        sh.settle()
        sh.model(("you looked up", {"commands": ["echo after"]}),
                 (".", {"need": [{"pane": "this /HIDDEN-PANE-MARK"}, {"pane": "this:1-50"}]}))
        before = len(sh.prompts())
        sh.type("echo after")
        sh.press("toggle")
        sh.shows("echo after")
        result_blocks = "\n".join(
            block.split("</result>")[0] for p in sh.prompts()[before:] for block in p.split("<result>\n")[1:]
        )
        self.assertNotIn("HIDDEN-PANE-MARK", result_blocks)

    def test_taking_a_suggestion_keeps_the_space(self):
        sh = self.quiet()
        sh.model((".", {"commands": ["true QUIET-MARK now"]}))
        sh.type(" true QUIET")
        sh.press("toggle")
        # Shown as the rest of the line, not as a replacement.
        sh.line_is("true QUIET-MARK now")
        sh.press("tab", "enter")
        sh.model((".", {"commands": ["echo suggested"]}))
        self.absent(sh, "QUIET-MARK")

    def test_turning_it_off_beats_a_request_still_running(self):
        sh = self.quiet()
        (sh.fake / "slow").write_text("0.5")
        sh.type("true QUIET-MARK")
        sh.press("toggle")
        sh.wait(sh.prompts, "the request")
        sh.press("toggle")
        time.sleep(0.8)
        self.assertEqual(sh.lines(), [])
        self.assertNotIn("QUIET-MARK", sh.kept())

    def test_recording_off_for_a_shell(self):
        sh = self.quiet()
        sh.run("zcc recording off --session")
        sh.wait(lambda: "recording is off in this shell" in sh.screen(), "the answer")
        sh.type("true QUIET-MARK")
        sh.press("toggle")
        sh.shows("echo suggested")
        sh.press("enter")
        sh.wait(lambda: sh.lines() == [], "the line file to go")
        sh.settle()
        self.assertNotIn("QUIET-MARK", sh.kept())


class Kept(BinaryTest):
    def test_a_line_that_is_over_stays_over(self):
        home = self.home()
        home.model((".", {"commands": ["ls"]}))
        (home.fake / "slow").write_text("0.6")
        home.zcc("begin", "--line", "1-1-1", "--cwd", str(home.work))
        fields = {"line": "1-1-1", "cwd": home.work, "buffer": "x", "delay": 0}
        p = subprocess.Popen([str(BIN), "suggest"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, env=home.env)
        p.stdin.write("".join(f"{k}={v}\0" for k, v in fields.items()).encode())
        p.stdin.close()
        while not home.prompts():
            time.sleep(0.02)
        (home.state / "lines/1-1-1").unlink()
        p.wait(5)
        self.assertEqual(list((home.state / "lines").iterdir()), [])
        # And one that was over before it started asks nothing.
        count = len(home.prompts())
        self.assertEqual(home.zcc("suggest", fields=fields).stdout, "")
        self.assertEqual(len(home.prompts()), count)

    def test_recording_off_for_a_directory(self):
        home = self.home()
        home.model((".", {"commands": ["ls"]}))
        self.assertEqual(home.zcc("recording", "off").stdout, "recording is off in this directory\n")
        home.suggest("a")
        home.finish("echo unseen")
        self.assertNotIn("unseen", home.kept())
        self.assertEqual(home.zcc("recording", "on").stdout, "recording is on\n")
        home.suggest("a", "1-1-2")
        home.finish("echo seen", "1-1-2")
        self.assertIn("echo seen", home.kept())

    def test_each_kind_can_be_turned_off(self):
        home = self.home()
        home.config(record="history = false\nnotes = false\nlog = false")
        home.model((".", {"commands": ["ls"]}))
        home.suggest("a")
        home.finish("echo unseen")
        self.assertNotIn("unseen", home.kept())

    def test_clearing(self):
        home = self.home()
        home.model((".", {"commands": ["ls"]}))
        home.suggest("a")
        home.finish("echo seen")
        self.assertIn("echo seen", home.zcc("log").stdout)
        self.assertEqual(home.zcc("history").stdout, "echo seen\n")
        home.zcc("history", "clear")
        self.assertEqual(home.zcc("history").stdout + home.zcc("log").stdout, "")

    def test_only_the_user_can_read_it(self):
        home = self.home()
        home.model((".", {"commands": ["ls"]}))
        home.suggest("a", "1-1-9")
        home.suggest("a")
        home.finish("ls")
        home.zcc("notes", "add", "x")
        home.zcc("permissions", "set", "other-panes", "never")
        files = [p for p in home.state.rglob("*") if p.is_file()]
        self.assertGreaterEqual(len(files), 5)
        for path in files:
            self.assertEqual(path.stat().st_mode & 0o077, 0, path)
        self.assertEqual(home.state.stat().st_mode & 0o077, 0)

    def test_the_log_leaves_out_what_was_read(self):
        home = self.home(files={"a.txt": "FILE-TEXT"})
        home.model(("FILE-TEXT", {"commands": ["cat a.txt"]}), (".", {"need": [{"read": "a.txt"}]}))
        self.assertEqual(home.suggest("show it"), ["ok", "cat a.txt"])
        home.finish("cat a.txt")
        self.assertNotIn("FILE-TEXT", home.kept())
        self.assertIn("looked up  read a.txt", home.zcc("log").stdout)

    def test_the_log_says_what_happened(self):
        home = self.home()
        home.model((".", {"commands": ["ls -la"]}))
        home.suggest("list")
        home.finish("ls -la", accepted="ls -la")
        entry = json.loads(home.zcc("log", "--json").stdout)
        self.assertEqual((entry["ran"], entry["accepted"], entry["status"]), ("ls -la", "ls -la", 0))
        self.assertEqual(entry["calls"][0]["model"], "fake/m")
