"""Colab 终端菜单。方向键、数字或 j/k，窄屏和无颜色终端也可用。"""

import locale
import os
import sys
import unicodedata


def fit(text, width):
    used = 0
    for i, char in enumerate(text):
        used += 2 if unicodedata.east_asian_width(char) in "WF" else 1
        if used > width:
            return text[:i]
    return text


def choose(title, description, items, lang="zh"):
    """返回选中项下标。取消或输入结束返回 -1。菜单输出与结果分开。"""
    if not items:
        return -1
    hint = "↑↓ or number   Enter select   q back" if lang == "en" else "↑↓ 或数字选择   回车确认   q 返回"

    def draw(screen):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        accent = curses.A_BOLD
        if curses.has_colors() and not os.environ.get("NO_COLOR"):
            try:
                curses.use_default_colors()
                curses.init_pair(1, curses.COLOR_CYAN, -1)
                accent |= curses.color_pair(1)
            except curses.error:
                pass
        index = 0
        while True:
            height, width = screen.getmaxyx()
            if height < 7 or width < 26:
                raise curses.error()
            screen.erase()

            def line(row, text, style=0, width=width):
                screen.addstr(row, 2, fit(text, width - 4).encode("utf-8"), style)

            line(0, "Colab  /  " + title, accent)
            detail = description.splitlines()[: height - 6]
            for row, text in enumerate(detail, 1):
                line(row, text, curses.A_DIM)
            top = len(detail) + 2
            line(top - 1, "─" * min(width - 4, 64), curses.A_DIM)
            size = height - top - 2
            first = max(0, min(index - size // 2, len(items) - size))
            for row, item in enumerate(items[first : first + size], first):
                prefix = "› " if row == index else "  "
                line(
                    top + row - first,
                    f"{prefix}{row + 1:2}  {item}",
                    curses.A_REVERSE | curses.A_BOLD if row == index else 0,
                )
            line(height - 1, f"{index + 1}/{len(items)}  {hint}", curses.A_DIM)
            screen.refresh()
            key = screen.getch()
            if key in (curses.KEY_UP, ord("k")):
                index = (index - 1) % len(items)
            elif key in (curses.KEY_DOWN, ord("j")):
                index = (index + 1) % len(items)
            elif key in (10, 13, curses.KEY_ENTER):
                return index
            elif key in (27, ord("q"), ord("Q"), ord("0")):
                return -1
            elif ord("1") <= key <= ord("9") and key - ord("1") < len(items):
                index = key - ord("1")

    # setup.sh 通过命令替换接收下标。curses 必须直接写终端。
    if sys.stdin.isatty() and sys.stderr.isatty() and os.getenv("TERM", "dumb") != "dumb":
        try:
            import curses

            # 通过 SSH 或旧版 macOS 启动时 LC_CTYPE 有时仍是 C。
            for encoding in ("", "C.UTF-8", "UTF-8", "en_US.UTF-8"):
                try:
                    locale.setlocale(locale.LC_CTYPE, encoding)
                    if "utf" in locale.nl_langinfo(locale.CODESET).lower():
                        break
                except locale.Error:
                    continue
            saved = os.dup(1)
            try:
                sys.stdout.flush()
                os.dup2(2, 1)
                return curses.wrapper(draw)
            finally:
                os.dup2(saved, 1)
                os.close(saved)
        except (ImportError, OSError):
            pass
        except curses.error:
            pass

    print(f"\nColab  /  {title}", file=sys.stderr)
    if description:
        print(description, file=sys.stderr)
    print("─" * 40, file=sys.stderr)
    for i, name in enumerate(items, 1):
        print(f"  {i:2}  {name}", file=sys.stderr)
    while True:
        print(
            "Choose [1], q back > " if lang == "en" else "选择 [1]，q 返回 > ",
            file=sys.stderr,
            end="",
            flush=True,
        )
        raw = sys.stdin.readline()
        if not raw or raw.strip().lower() in ("q", "0"):
            return -1
        value = raw.strip() or "1"
        if value.isdecimal() and 1 <= int(value) <= len(items):
            return int(value) - 1


if __name__ == "__main__":
    try:
        print(choose(sys.argv[2], sys.argv[3], sys.argv[4:], sys.argv[1]))
    except KeyboardInterrupt:
        print(-1)
