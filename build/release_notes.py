# 从 build/README.txt 抽出最新一节更新日志，写成 release-notes.md，
# 供发布工作流用作 GitHub Release 说明（body_path）。节首的版本号行
# 本身不进说明（发布页标题已带版本号）。
import re
from pathlib import Path

src = Path(__file__).with_name("README.txt").read_text(encoding="utf-8")
lines = src.splitlines()
out, seen = [], 0
for line in lines:
    if re.match(r"^v\d+\.\d+\.\d+\s*$", line):
        seen += 1
        if seen == 2:
            break
        continue  # 跳过最新节的版本标题行
    out.append(line)
text = "\n".join(out).strip() + "\n"
Path("release-notes.md").write_text(text, encoding="utf-8")
print("release-notes.md:", len(text), "chars")
