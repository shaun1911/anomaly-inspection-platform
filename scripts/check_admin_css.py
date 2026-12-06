"""admin.html / panel.html 内联 CSS 的静态体检：括号配平、非法 `//` 注释、未闭合的 var()。

改样式时，浏览器不会因为一处 `//` 注释就报错——它会静默丢掉后面整条规则，
在无浏览器环境下只能靠这个脚本先兜一层。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

DEFAULT_FILES = (Path("aip/web/admin.html"), Path("aip/web/panel.html"))


def check(path: Path) -> list[str]:
    if not path.exists():
        return [f"{path} 不存在"]
    text = path.read_text(encoding="utf-8")
    blocks = re.findall(r"<style>(.*?)</style>", text, re.S)
    if not blocks:
        return [f"{path} 找不到 <style>"]
    css = max(blocks, key=len)
    problems: list[str] = []

    if re.search(r"^\s*//", css, re.M):
        for match in re.finditer(r"^\s*//.*$", css, re.M):
            line = css[: match.start()].count("\n") + 1
            problems.append(f"第 {line} 行用了 // 注释（CSS 不认，会吞掉后面一条规则）")

    opens, closes = css.count("{"), css.count("}")
    if opens != closes:
        problems.append(f"花括号不配平：{{ {opens} 个 / }} {closes} 个")

    depth = 0
    for index, char in enumerate(css):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                problems.append(f"位置 {index} 出现了多余的 }}")
                break
    if depth > 0:
        problems.append(f"末尾还有 {depth} 个未闭合的 {{")

    for match in re.finditer(r"var\((--[\w-]+)", css):
        name = match.group(1)
        if not re.search(rf"{re.escape(name)}\s*:", css):
            problems.append(f"用了未声明的变量 {name}")

    if "\\n" in css:
        problems.append("CSS 里出现字面量 \\n（多半是拼接时漏了换行）")

    if not problems:
        used = {m.group(1) for m in re.finditer(r"var\((--[\w-]+)", css)}
        print(f"OK {path.name}：{len(css.splitlines())} 行，{opens} 个规则块，引用 {len(used)} 个变量")
    return problems


def main(argv: list[str]) -> int:
    files = [Path(a) for a in argv] or list(DEFAULT_FILES)
    failed = 0
    for path in files:
        problems = check(path)
        if problems:
            failed += 1
            print(f"CSS 体检不通过：{path}")
            for problem in problems:
                print("  - " + problem)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
