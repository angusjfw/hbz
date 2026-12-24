#!/usr/bin/env python3
"""Opens a shell for trying the zsh layer by hand, against canned replies.

It has the plugins in daily use, a sample project, made-up history and a home of
its own, which is removed on exit.
"""

import signal
import subprocess
import sys

from harness import MISSING, Home

FILES = {
    "package.json": '{\n  "name": "sample-shop",\n  "scripts": {\n    "dev": "vite --port 3000",\n    "test": "vitest"\n  }\n}\n',
    "README.md": "# Sample shop\n\nStart it with `npm run dev`.\n",
    "src/main.ts": "console.log('hello')\n",
    "src/basket.ts": "export const basket = []\n",
    "logs/old.log": "one\ntwo\n",
}
HISTORY = ["npm install", "git status", "docker run -it alpine", "npm test", "docker ps -a", "git log --stat"]
QUESTIONS = ("dir:work\tread files in ~/sample-shop?\n"
             "other-panes\tread your other tmux panes?\n"
             "global-history\tsearch all of your shell history?\n")

GUIDE = """
  Type a line, then Ctrl-G. Each of these shows one state (replies are canned, about 1s each):

    git l                 a suggestion that finishes what you typed; Up and Down for others
    biggest files here    a suggestion that replaces it; Up past the last one asks for more
    run this app          a single suggestion; Up says there are no more
    long one              a suggestion longer than the line
    which-app             an answer in words, not a command
    ask about it          a question part way through a line; Tab to answer it
    fail                  an error
    slow                  a timeout, after 4s
    none                  nothing to suggest

  Then: Tab takes it, Enter runs only what you typed, Ctrl-G again turns it off, and typing
  while it is on asks again after a pause. Off, or with nothing suggested, Tab, Up and Down
  are your usual ones.

  The first Ctrl-G asks three questions. `ask-again` brings them back; `guide` prints this.
"""

EXTRA = """
guide() { cat $HOME/guide }
ask-again() { rm -f $HOME/fake/answer-*(N); print 'the next Ctrl-G will ask again' }
guide
"""


def main():
    if MISSING:
        sys.exit(f"not installed: {', '.join(MISSING)}")
    # Closing the window still removes the home.
    signal.signal(signal.SIGHUP, lambda *_: sys.exit())
    home = Home(env={"FAKE_DELAY": "1"}, history=HISTORY, files=FILES, work="sample-shop")
    try:
        (home.home / "guide").write_text(GUIDE)
        (home.fake / "questions").write_text(QUESTIONS)
        with open(home.home / ".zshrc", "a") as rc:
            rc.write(EXTRA)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=home.work, env=home.env)
        subprocess.run(["zsh"], cwd=home.work, env=home.env)
    finally:
        home.close()


main()
