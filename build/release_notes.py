# 生成 GitHub Release 说明（release-notes.md）：中文、英文两份，
# 各收进一个可折叠块。中文取 build/CHANGELOG.zh.txt 最新一节，
# 英文取 build/README.txt 最新一节；节首的版本号行不进说明
# （发布页标题已带版本号）。供发布工作流 body_path 使用。
import re
from pathlib import Path

HERE = Path(__file__).parent


def top_section(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    out, seen = [], 0
    for line in lines:
        if re.match(r"^v\d+\.\d+\.\d+\s*$", line):
            seen += 1
            if seen == 2:
                break
            continue
        out.append(line)
    return "\n".join(out).strip()


zh = top_section(HERE / "CHANGELOG.zh.txt")
en = top_section(HERE / "README.txt")
text = (
    "<details>\n<summary><h2>简体中文</h2></summary>\n\n" + zh + "\n\n</details>\n\n"
    "<details>\n<summary><h2>English</h2></summary>\n\n" + en + "\n\n</details>\n"
)
Path("release-notes.md").write_text(text, encoding="utf-8")
print("release-notes.md:", len(text), "chars")
