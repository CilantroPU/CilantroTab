# 生成 GitHub Release 说明：英文、中文两份，各收进一个可折叠块
# （英文在前）。英文取 build/README.txt、中文取
# build/CHANGELOG.zh.txt 中对应版本的一节；节首的版本号行不进
# 说明（发布页标题已带版本号）。
# 用法：python build/release_notes.py [vX.Y.Z] [输出文件]
# 缺省版本 = 最新一节；缺省输出 = release-notes.md（发布工作流用）。
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent


def section(path, version):
    lines = path.read_text(encoding="utf-8").splitlines()
    out, active = [], version is None
    for line in lines:
        m = re.match(r"^v(\d+\.\d+\.\d+)\s*$", line)
        if m:
            if active and out:
                break
            active = version is None or m.group(1) == version.lstrip("v")
            continue
        if active:
            out.append(line)
    text = "\n".join(out).strip()
    if not text:
        raise SystemExit("no section for %s in %s" % (version, path.name))
    return text


def main():
    version = sys.argv[1] if len(sys.argv) > 1 else None
    out_name = sys.argv[2] if len(sys.argv) > 2 else "release-notes.md"
    en = section(HERE / "README.txt", version)
    zh = section(HERE / "CHANGELOG.zh.txt", version)
    text = (
        "<details>\n<summary><h2>English</h2></summary>\n\n" + en + "\n\n</details>\n\n"
        "<details>\n<summary><h2>简体中文</h2></summary>\n\n" + zh + "\n\n</details>\n"
    )
    Path(out_name).write_text(text, encoding="utf-8")
    print(out_name, ":", len(text), "chars")


if __name__ == "__main__":
    main()
