"""The zsh layer, driven by key presses, with the plugins in daily use.

Run with tests/run.py. The replies come from fake-zcc.
"""

import unittest

from harness import ZVM, ShellTest

HISTORY = ["docker run -it alpine", "git status", "docker ps -a", "ls -la"]


def field(call, name):
    return [f.split("=", 1)[1] for f in call if f.startswith(name + "=")]


class Suggesting(ShellTest):
    def test_nothing_happens_until_turned_on(self):
        sh = self.shell()
        sh.type("git l")
        sh.settle(0.6)
        self.assertEqual(sh.line(), "git l")
        self.assertEqual(sh.log(), "")

    def test_ghost_text_follows_what_is_typed(self):
        sh = self.shell()
        sh.type("git l")
        sh.press("toggle")
        sh.line_is("git log --oneline -20  1/3")
        self.assertIn("git l\x1b[90mog --oneline -20", sh.screen(colour=True))

    def test_plain_english_shows_the_command_after_an_arrow(self):
        sh = self.shell()
        sh.type("biggest files here")
        sh.press("toggle")
        sh.line_is("biggest files here  ⇥ du -ah . | sort -rh | head -20  1/2")

    def test_typing_while_on_asks_after_a_pause(self):
        sh = self.shell()
        sh.press("toggle")
        sh.line_is("✦")
        for c in "biggest":
            sh.type(c)
        sh.shows("du -ah")
        self.assertEqual([field(c, "buffer") for c in sh.calls("suggest")], [["biggest"]])

    def test_tab_replaces_the_line_without_running_it(self):
        sh = self.shell()
        sh.type("biggest files here")
        sh.press("toggle")
        sh.shows("1/2")
        sh.press("tab")
        sh.line_is("du -ah . | sort -rh | head -20  ✦")
        self.assertEqual(sh.calls("finish"), [])

    def test_editing_after_tab_asks_again_and_says_what_was_taken(self):
        sh = self.shell()
        sh.type("run this app")
        sh.press("toggle")
        sh.shows("npm run dev")
        sh.press("tab")
        sh.line_is("npm run dev  ✦")
        sh.type(" --port 1")
        sh.wait(lambda: len(sh.calls("suggest")) == 2, "a second request")
        self.assertEqual(field(sh.calls("suggest")[1], "accepted"), ["npm run dev"])

    def test_up_and_down_go_through_suggestions(self):
        sh = self.shell()
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        sh.press("up")
        sh.line_is("git log --stat -5  2/3")
        sh.press("up")
        sh.line_is("git ls-files  3/3")
        sh.press("down", "down", "down")
        sh.line_is("git log --oneline -20  1/3")

    def test_up_past_the_last_asks_for_more(self):
        sh = self.shell()
        sh.type("biggest")
        sh.press("toggle")
        sh.shows("1/2")
        sh.press("up")
        sh.shows("2/2")
        sh.press("up")
        sh.line_is("biggest  ⇥ find . -type f -size +10M  3/3")
        self.assertEqual(field(sh.calls("suggest")[1], "more"), ["1"])

    def test_no_more_to_be_had(self):
        sh = self.shell()
        sh.type("run it")
        sh.press("toggle")
        sh.shows("npm run dev")
        sh.press("up")
        sh.line_is("run it  ⇥ npm run dev  ✦ no more suggestions")

    def test_typing_along_the_ghost_text_keeps_it(self):
        sh = self.shell()
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        sh.type("og --one")
        sh.line_is("git log --oneline -20")
        sh.settle(0.6)
        self.assertEqual(len(sh.calls("suggest")), 1)

    def test_typing_something_else_drops_it_and_asks_again(self):
        sh = self.shell()
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        sh.press("backspace")
        sh.type("x")
        sh.shows("echo")
        self.assertEqual(field(sh.calls("suggest")[1], "buffer"), ["git x"])

    def test_a_late_reply_to_an_old_line_is_not_shown(self):
        sh = self.shell(env={"FAKE_DELAY": "0.6"})
        sh.type("run it")
        sh.press("toggle")
        sh.line_is("run it  ✦ …")
        sh.type(" git")
        sh.settle(0.4)
        self.assertEqual(sh.line(), "run it git  ✦ …")
        sh.line_is("run it git  ⇥ npm run dev")

    def test_wildcards_in_the_line_are_not_patterns(self):
        sh = self.shell()
        sh.type("echo [a-z]* $(x)")
        sh.press("toggle")
        sh.line_is("echo [a-z]* $(x) world")

    def test_paste_is_one_request(self):
        sh = self.shell()
        sh.press("toggle")
        sh.paste("biggest files in this directory")
        sh.shows("du -ah")
        self.assertEqual(len(sh.calls("suggest")), 1)

    def test_a_suggestion_longer_than_the_line_wraps(self):
        sh = self.shell(width=60)
        sh.type("long one")
        sh.press("toggle")
        sh.shows("cleanup-report.txt")
        sh.press("tab")
        sh.settle()
        self.assertTrue(sh.line().endswith("tee -a cleanup-report.txt  ✦"), sh.line())

    def test_messages_and_errors_show_beside_the_line(self):
        for typed, shown in (("which-app", "✦ two apps here, web and api: say which one"),
                             ("fail", "✦ claude: not logged in"),
                             ("none", "✦ no suggestion"),
                             ("crash", "✦ no reply")):
            with self.subTest(typed):
                sh = self.shell()
                sh.type(typed)
                sh.press("toggle")
                sh.line_is(f"{typed}  {shown}")
                sh.press("enter")
                sh.wait(lambda: "command not found" in sh.screen(), "the typed line to run")
                self.assertNotIn("✦", sh.screen())


class DeepMode(ShellTest):
    def test_ctrl_b_starts_deep_mode_even_when_off(self):
        sh = self.shell()
        sh.type("run it")
        sh.press("C-b")
        sh.line_is("run it  ⇥ npm run start:local  ✧")
        self.assertEqual(field(sh.calls("suggest")[0], "deep"), ["1"])

    def test_ctrl_b_upgrades_from_fast_and_toggles_deep_off(self):
        sh = self.shell()
        sh.type("run it")
        sh.press("toggle")
        sh.line_is("run it  ⇥ npm run dev")
        sh.press("C-b")
        sh.line_is("run it  ⇥ npm run start:local  ✧")
        self.assertEqual([field(c, "deep") for c in sh.calls("suggest")], [["0"], ["1"]])
        # Pressing Ctrl-B again leaves the assistant on, turning deep mode off.
        sh.press("C-b")
        sh.shows("npm run start:local")
        # Ctrl-G still turns the whole assistant off.
        sh.press("toggle")
        sh.line_is("run it")

    def test_up_past_last_escalates_to_deep_when_configured(self):
        sh = self.shell(config={"deep": "fake/deep"})
        sh.type("biggest")
        sh.press("toggle")
        sh.shows("1/2")
        sh.press("up", "up")
        sh.line_is("biggest  ⇥ find . -type f -size +10M  3/3  ✧")
        self.assertEqual(field(sh.calls("suggest")[1], "more"), ["1"])
        self.assertEqual(field(sh.calls("suggest")[1], "deep"), ["1"])

    def test_background_deep_shows_indicator_and_appends_without_replacing(self):
        sh = self.shell(
            env={"FAKE_BG_DELAY": "0.5"},
            config={"text": "deep_background = true", "deep": "fake/deep"},
        )
        sh.type("run it")
        sh.press("toggle")
        # Fast suggestion appears right away alongside the deep-thinking diamond.
        sh.line_is("run it  ⇥ npm run dev  ✧ …")
        # Once background deep completes, slot 1 stays untouched and slot 2 is appended.
        sh.line_is("run it  ⇥ npm run dev  1/2  ✧")
        self.assertEqual(field(sh.calls("suggest")[1], "refine"), ["1"])
        self.assertEqual(field(sh.calls("suggest")[1], "deep"), ["1"])
        # Up moves to the appended deep suggestion.
        sh.press("up")
        sh.line_is("run it  ⇥ npm run start:local  2/2  ✧")

    def test_tab_accepts_slot_1_even_while_background_deep_is_running(self):
        sh = self.shell(
            env={"FAKE_BG_DELAY": "0.6"},
            config={"text": "deep_background = true", "deep": "fake/deep"},
        )
        sh.type("run it")
        sh.press("toggle")
        sh.line_is("run it  ⇥ npm run dev  ✧ …")
        sh.press("tab")
        sh.line_is("npm run dev  ✦")
        sh.settle(0.8)
        self.assertEqual(sh.line(), "npm run dev  ✦")


class Running(ShellTest):
    def test_enter_runs_what_was_typed_never_the_ghost_text(self):
        sh = self.shell()
        sh.type("echo hi")
        sh.press("toggle")
        sh.shows("hi world")
        sh.press("enter")
        sh.wait(lambda: "\nhi\n" in sh.screen(), "the output")
        self.assertNotIn("world", sh.screen())
        self.assertNotIn("✦", sh.screen())

    def test_off_again_for_the_next_line(self):
        sh = self.shell()
        sh.type("echo hi")
        sh.press("toggle", "enter")
        sh.wait(lambda: "\nhi\n" in sh.screen(), "the output")
        sh.type("biggest")
        sh.settle(0.6)
        self.assertEqual(sh.line(), "biggest")

    def test_ctrl_c_leaves_no_ghost_text_behind(self):
        sh = self.shell()
        sh.type("biggest")
        sh.press("toggle")
        sh.shows("1/2")
        sh.press("ctrl-c")
        sh.wait(lambda: sh.line() == "", "a new prompt")
        self.assertIn("biggest", sh.screen())
        self.assertNotIn("du -ah", sh.screen())
        sh.wait(lambda: not sh.lines(), "the line's context to go")

    def test_ctrl_c_still_reaches_a_trap_of_the_users(self):
        sh = self.shell()
        sh.run("TRAPINT() { print trapped; return 130 }")
        sh.type("biggest")
        sh.press("toggle")
        sh.shows("1/2")
        sh.press("ctrl-c")
        sh.wait(lambda: "biggesttrapped" in sh.screen(), "the trap, on a clean line")
        sh.run("functions TRAPINT")
        sh.wait(lambda: "TRAPINT () {" in sh.screen(), "the trap to be kept")

    def test_multi_line_commands(self):
        sh = self.shell()
        sh.type("for i in 1 2; do")
        sh.press("toggle")
        sh.shows("⇥")
        sh.press("enter")
        sh.type("echo n$i; done")
        sh.press("enter")
        sh.wait(lambda: "\nn1\nn2\n" in sh.screen(), "the loop to run")
        sh.wait(lambda: sh.calls("finish"), "the line to be passed on")
        self.assertEqual(field(sh.calls("finish")[0], "command"), ["for i in 1 2; do\necho n$i; done"])

    def test_vared_is_left_alone(self):
        sh = self.shell()
        sh.run("x=git; vared x")
        sh.settle()
        sh.press("toggle")
        sh.type(" l")
        sh.settle(0.6)
        self.assertEqual(sh.log(), "")


class Keys(ShellTest):
    """Every key does what it did before, once the assistant is off."""

    def test_restored_when_turned_off(self):
        sh = self.shell()
        before = sh.bindings()
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        self.assertNotEqual(sh.bindings(), before)
        sh.press("toggle")
        sh.line_is("git l")
        self.assertEqual(sh.bindings(), before)

    def test_restored_after_running(self):
        sh = self.shell()
        before = sh.bindings()
        sh.type("echo hi")
        sh.press("toggle")
        sh.shows("world")
        sh.press("tab", "enter")
        sh.wait(lambda: "\nhi world\n" in sh.screen(), "the output")
        self.assertEqual(sh.bindings(), before)

    def test_restored_after_ctrl_c(self):
        sh = self.shell()
        before = sh.bindings()
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        sh.press("ctrl-c")
        sh.wait(lambda: sh.line() == "", "a new prompt")
        self.assertEqual(sh.bindings(), before)

    @unittest.skipUnless(ZVM, "zsh-vi-mode not installed")
    def test_restored_when_vi_mode_binds_its_keys_meanwhile(self):
        # zsh-vi-mode binds normal mode's keys on first entering it.
        plain = self.shell()
        plain.type("git l")
        plain.press("esc")
        plain.settle()
        sh = self.shell()
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        sh.press("esc")
        sh.settle()
        sh.press("toggle")
        sh.settle()
        self.assertEqual(sh.bindings(), plain.bindings())

    @unittest.skipUnless(ZVM, "zsh-vi-mode not installed")
    def test_toggle_works_in_normal_mode(self):
        sh = self.shell()
        sh.type("git l")
        sh.press("esc")
        sh.settle()
        sh.press("toggle")
        sh.shows("1/3")
        sh.press("tab")
        sh.shows("git log --oneline -20  ✦")

    def test_up_and_down_search_history_with_nothing_suggested(self):
        for on in (False, True):
            with self.subTest(on=on):
                sh = self.shell(history=HISTORY)
                if on:
                    sh.press("toggle")
                mark = "  ✦" if on else ""
                sh.type("docker")
                sh.press("up")
                sh.line_is("docker ps -a" + mark)
                sh.press("up")
                sh.line_is("docker run -it alpine" + mark)
                sh.press("down")
                sh.line_is("docker ps -a" + mark)
                sh.press("down")
                sh.line_is("docker" + mark)
                sh.settle(0.6)
                self.assertEqual(sh.calls("suggest"), [])

    def test_down_starts_a_search_as_it_does_without_the_assistant(self):
        lines = []
        for on in (False, True):
            sh = self.shell(history=HISTORY)
            if on:
                sh.press("toggle")
            sh.type("docker")
            for key in ("down", "up", "up", "down"):
                sh.press(key)
                sh.settle()
                lines.append(sh.line().removesuffix("  ✦"))
        self.assertEqual(lines[:4], lines[4:])

    def test_a_borrowed_widget_still_knows_its_own_name(self):
        # history-substring-search-down, among others, looks at $WIDGET.
        sh = self.shell()
        sh.run("named() { LBUFFER+=$WIDGET }; zle -N named; bindkey -M viins '^I' named")
        sh.settle()
        sh.press("toggle", "tab")
        sh.shows("named")
        self.assertNotIn("_zcc", sh.line())

    def test_tab_completes_with_nothing_suggested(self):
        files = {"alpha-one.txt": "", "alpha-two.txt": "", "beta.txt": ""}
        for on in (False, True):
            with self.subTest(on=on):
                sh = self.shell(files=files)
                if on:
                    sh.press("toggle")
                sh.type("cat al")
                sh.press("tab")
                sh.wait(lambda: "alpha-" in sh.line(), "the common part")
                sh.press("tab", "tab")
                sh.wait(lambda: "alpha-two.txt" in sh.screen(), "a menu")
                sh.press("tab")
                sh.settle()
                self.assertRegex(sh.screen(), r"❯ cat alpha-(one|two)\.txt")

    def test_fzf_completion_and_history_search(self):
        for on in (False, True):
            with self.subTest(on=on):
                sh = self.shell(files={"needle.txt": ""}, history=HISTORY)
                if on:
                    sh.press("toggle")
                sh.type("cat **")
                sh.press("tab")
                sh.wait(lambda: "1/1" in sh.screen() or "needle.txt" in sh.screen(), "fzf")
                sh.press("enter")
                sh.wait(lambda: "cat needle.txt" in sh.screen(), "the file")
                sh.press("C-u")

    def test_the_users_own_binding_made_meanwhile_is_kept(self):
        sh = self.shell()
        sh.run("other() { LBUFFER+=X }; zle -N other; swap() { bindkey -M viins '^I' other }; zle -N swap; "
               "bindkey -M viins '^X^B' swap")
        sh.settle()
        sh.press("toggle")
        sh.line_is("✦")
        sh.press("C-x", "C-b", "toggle")
        sh.line_is("")
        sh.press("tab")
        sh.line_is("X")


class Questions(ShellTest):
    QUESTIONS = "dir:work\tread files in ~/work?\nglobal-history\tsearch all of your shell history?\n"

    def asking(self, **options):
        sh = self.shell(**options)
        (sh.fake / "questions").write_text(self.QUESTIONS)
        return sh

    def answers(self, sh):
        return [c[c.index("--") + 1:] for c in sh.calls("answer")]

    def test_answers(self):
        sh = self.asking()
        sh.type("git l")
        sh.press("toggle")
        sh.wait(lambda: "read files in ~/work?  [1] just this line  [2] always  [3] never" in sh.screen(), "a question")
        self.assertEqual(sh.calls("suggest"), [])
        sh.type("1")
        sh.wait(lambda: "search all of your shell history?" in sh.screen(), "the second question")
        sh.type("3")
        sh.line_is("git log --oneline -20  1/3")
        self.assertEqual(self.answers(sh), [["dir:work", "once"], ["global-history", "never"]])

        sh.press("ctrl-c")
        sh.settle()
        sh.press("toggle")
        sh.wait(lambda: "read files in ~/work?" in sh.screen(), "the question answered once to come back")
        sh.type("2")
        sh.settle()
        self.assertEqual(self.answers(sh)[-1], ["dir:work", "always"])
        sh.press("toggle", "toggle")
        sh.settle()
        self.assertNotIn("[1]", sh.screen())

    def test_typing_on_is_no_answer_and_is_kept(self):
        sh = self.asking()
        sh.press("toggle")
        sh.wait(lambda: "[1]" in sh.screen(), "a question")
        sh.type("always on my mind")
        sh.shows("always on my mind")
        self.assertEqual(sh.calls("answer"), [])
        self.assertNotIn("[1]", sh.screen())

    def test_keys_typed_before_the_question_are_no_answer(self):
        sh = self.asking()
        sh.tmux("send-keys", "C-g", "2", "2", "x")
        sh.wait(lambda: "[1]" in sh.screen() or "22x" in sh.line(), "a question")
        sh.settle()
        sh.press("esc")
        sh.shows("22x")
        self.assertEqual(sh.calls("answer"), [])

    def test_escape_and_arrows_are_no_answer(self):
        for key in ("esc", "up", "enter"):
            with self.subTest(key):
                sh = self.asking()
                sh.type("git l")
                sh.press("toggle")
                sh.wait(lambda: "[1]" in sh.screen(), "a question")
                sh.press(key)
                sh.line_is("git log --oneline -20  1/3")
                self.assertEqual(sh.calls("answer"), [])

    def test_a_question_that_comes_up_mid_line_waits_for_tab(self):
        sh = self.shell()
        sh.type("ask about it")
        sh.press("toggle")
        sh.line_is("ask about it  ✦ read files in ~/other?  ⇥ to answer")
        sh.press("tab")
        sh.wait(lambda: "[1] just this line" in sh.screen(), "the choices")
        sh.type("1")
        sh.line_is("ask about it  ⇥ less ~/other/README.md")
        self.assertEqual(self.answers(sh), [["dir:other", "once"]])

    def test_typing_past_a_mid_line_question(self):
        sh = self.shell()
        sh.type("ask")
        sh.press("toggle")
        sh.shows("to answer")
        sh.press("C-w")
        sh.type("run it")
        sh.line_is("run it  ⇥ npm run dev")


class Recording(ShellTest):
    """What reaches `finish`, which records it, and what outlives the line."""

    def test_a_line_run_with_the_assistant_on_is_passed_on(self):
        sh = self.shell()
        sh.type("run it")
        sh.press("toggle")
        sh.shows("npm run dev")
        self.assertEqual(len(sh.lines()), 1)
        sh.press("tab")
        sh.press("C-w")
        sh.type("test")
        sh.press("enter")
        sh.wait(lambda: sh.calls("finish"), "the line to be passed on")
        call = sh.calls("finish")[0]
        self.assertEqual(field(call, "command"), ["npm run test"])
        self.assertEqual(field(call, "accepted"), ["npm run dev"])
        self.assertNotEqual(field(call, "status"), ["0"])
        sh.wait(lambda: not sh.lines(), "the line's context to go")

    def test_a_line_run_with_it_off_is_not(self):
        sh = self.shell()
        sh.run("echo plain")
        sh.settle(0.5)
        self.assertEqual(sh.log(), "")

    def test_turning_it_off_first_keeps_the_line_out(self):
        sh = self.shell()
        sh.type("echo quiet")
        sh.press("toggle")
        sh.shows("world")
        sh.press("toggle")
        sh.line_is("echo quiet")
        self.assertEqual(sh.lines(), [])
        sh.press("enter")
        sh.settle(0.5)
        self.assertEqual(sh.calls("finish"), [])
        # Later requests hear of it only as something to leave out.
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        call = sh.calls("suggest")[-1]
        self.assertEqual(field(call, "recent"), [])
        self.assertEqual(field(call, "hidden"), ["echo quiet"])

    def test_turning_it_off_and_on_again_records_the_line(self):
        sh = self.shell()
        sh.type("echo loud")
        sh.press("toggle", "toggle", "toggle")
        sh.shows("world")
        sh.press("enter")
        sh.wait(lambda: sh.calls("finish"), "the line to be passed on")

    def test_a_line_starting_with_a_space_is_private(self):
        sh = self.shell()
        sh.type(" echo spaced")
        sh.press("toggle", "enter")
        sh.settle(0.5)
        self.assertEqual(sh.calls("finish"), [])
        self.assertEqual(sh.lines(), [])
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        call = sh.calls("suggest")[-1]
        self.assertEqual(field(call, "recent"), [])
        self.assertEqual(len(field(call, "hidden")), 1)

    def test_recent_commands_carry_their_result(self):
        sh = self.shell()
        sh.run("true one")
        sh.run("false two")
        sh.type("git l")
        sh.press("toggle")
        sh.shows("1/3")
        self.assertEqual(field(sh.calls("suggest")[0], "recent"), ["0\ttrue one", "1\tfalse two"])

    def test_leaving_the_shell_removes_the_lines_context(self):
        sh = self.shell()
        sh.press("toggle")
        sh.line_is("✦")
        self.assertEqual(len(sh.lines()), 1)
        sh.press("C-d")
        sh.wait(lambda: not sh.lines(), "the line's context to go")
