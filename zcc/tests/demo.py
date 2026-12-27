#!/usr/bin/env python3
"""Records demo.svg: the real zcc in a real shell, with a sample project.

The replies are scripted, so the recording is the same each time.
"""

import re
import time
from html import escape
from pathlib import Path

from harness import CRATE, Shell

COLUMNS, ROWS = 80, 11
WIDTH, HEIGHT, PAD = 8.4, 19, 16
PAPER, INK = "#FFFFF0", "#424242"  # theme/palette
COLOURS = {"31": "#B85C57", "32": "#57864E", "33": "#8F7634", "34": "#2A8DC5", "35": "#8888C7", "36": "#6AA7A8",
           "37": "#999957", "90": "#999957"}
FILES = {
    "package.json": '{\n  "name": "sample-shop",\n  "scripts": { "dev": "vite --port 3000" }\n}\n',
    "package-lock.json": '{\n  "name": "sample-shop",\n  "lockfileVersion": 3\n}\n' + (" " * 12000) + "\n",
    "docker-compose.yml": "services:\n  db:\n    image: postgres:16\n",
    "src/basket.ts": "export const basket = []\n",
    "README.md": "# Sample shop\n\nStart locally:\n\n```sh\ndocker compose up -d && npm run dev\n```\n",
}


def record(sh, frames):
    """Types and presses keys, keeping each new screen, the key and when it appeared."""
    start = time.time()
    caption = ""

    def watch(seconds):
        end = time.time() + seconds
        while time.time() < end:
            screen = sh.screen(colour=True)
            if not frames or frames[-1][1:] != (screen, caption):
                frames.append((time.time() - start, screen, caption))
            time.sleep(0.03)

    def write(text):
        nonlocal caption
        caption = ""
        for c in text:
            sh.type(c)
            watch(0.05)

    def press(key, label, then):
        nonlocal caption
        caption = label
        sh.press(key)
        watch(then)

    def pause(seconds):
        nonlocal caption
        caption = ""
        watch(seconds)

    watch(0.6)
    write("du ")
    press("toggle", "Ctrl-G", 1.8)
    press("tab", "Tab", 1.1)
    press("enter", "Enter", 1.8)
    write("run this app")
    press("toggle", "Ctrl-G", 1.8)
    press("up", "Up", 1.4)
    pause(0.3)
    press("up", "Up", 2.6)
    press("tab", "Tab", 2.2)
    return time.time() - start


def spans(line):
    """A line of tmux output as (column, text, colour, bold)."""
    colour, bold, column = INK, False, 0
    for code, text in re.findall(r"\x1b\[([\d;]*)m|([^\x1b]+)", line):
        if text:
            if text.strip():
                yield column, text, colour, bold
            column += len(text)
            continue
        for part in (code or "0").split(";"):
            if part in ("0", ""):
                colour, bold = INK, False
            elif part == "1":
                bold = True
            elif part == "39":
                colour = INK
            elif part in COLOURS:
                colour = COLOURS[part]


def svg(frames, length):
    w, h = COLUMNS * WIDTH + 2 * PAD, ROWS * HEIGHT + 2 * PAD
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h}" width="{w:.0f}" height="{h}" '
           f'font-family="ui-monospace, Menlo, Consolas, monospace" font-size="14">',
           f'<rect width="100%" height="100%" rx="8" fill="{PAPER}"/>', "<style>g{visibility:hidden}"]
    for i, (at, *_) in enumerate(frames):
        a = 100 * at / length
        b = 100 * (frames[i + 1][0] if i + 1 < len(frames) else length) / length
        before = "" if i == 0 else f"0%,{a - 0.001:.3f}%{{visibility:hidden}}"
        out.append(f"@keyframes f{i}{{{before}{0 if i == 0 else a:.3f}%,{b - 0.002:.3f}%{{visibility:visible}}"
                   f"{b - 0.001:.3f}%,100%{{visibility:hidden}}}}#f{i}{{animation:f{i} {length:.1f}s step-end infinite}}")
    out.append("</style>")
    for i, (_, screen, caption) in enumerate(frames):
        out.append(f'<g id="f{i}">')
        for row, line in enumerate(screen.split("\n")[:ROWS]):
            for column, text, colour, bold in spans(line):
                weight = ' font-weight="bold"' if bold else ""
                out.append(f'<text x="{PAD + column * WIDTH:.1f}" y="{PAD + (row + 0.75) * HEIGHT:.1f}" fill="{colour}"{weight} '
                           f'xml:space="preserve" textLength="{len(text) * WIDTH:.1f}">{escape(text)}</text>')
        if caption:
            out.append(f'<text x="{w - PAD}" y="{h - PAD}" text-anchor="end" fill="{INK}" font-weight="bold">{caption}</text>')
        out.append("</g>")
    return "\n".join([*out, "</svg>\n"])


def main():
    sh = Shell(
        width=COLUMNS,
        fake=False,
        files=FILES,
        work="sample-shop",
        config=dict(deep="fake/deep", context='directories = "allow"\nother_panes = "deny"\nglobal_history = "allow"'),
    )
    try:
        sh.model(("The line now:\ndu ", {"commands": ["du -ah . | sort -rh | head -3"]}),
                 ("read README.md.*wants different ones.*The line now:\nrun this",
                  {"commands": ["docker compose up -d && npm run dev"]}),
                 ("wants different ones.*The line now:\nrun this",
                  {"need": [{"read": "README.md"}]}),
                 ("The line now:\nrun this", {"commands": ["npm run dev", "npm start"]}))
        (sh.fake / "slow").write_text("0.45")
        frames = []
        length = record(sh, frames)
    finally:
        sh.close()
    (CRATE / "demo.svg").write_text(svg(frames, length))
    print(f"demo.svg: {len(frames)} frames, {length:.0f}s")


main()
