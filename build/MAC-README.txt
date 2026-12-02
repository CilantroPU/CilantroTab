CilantroTab macOS 版使用说明
============================

适用机型
--------
- Apple 芯片（M1/M2/M3/M4）的 Mac，macOS 11 或更高。
- Intel 芯片的 Mac 暂时用不了：浏览器内核（fingerprint-chromium）官方只发布
  Apple 芯片版，Intel 版内核不存在。这不是客户端的问题，等上游出包才行。

怎么打包（在 Mac 上操作一次）
----------------------------
1. 把项目源码（CilantroTab 更新包解压后的整份目录）拷到 Mac。
2. 需要 Python 3.11 以上。没有的话：
   - 装了 Homebrew：终端执行 brew install python@3.12
   - 或到 python.org 下载 macOS 官方安装包。
3. 终端进入项目根目录，执行：bash build/build.sh
   （首次会联网装打包依赖，约 3-5 分钟。）
4. 产物在 build/release/CilantroTab-mac-portable.zip。

怎么运行
--------
- 解压上面的 zip，把 CilantroTab.app 拖到任意文件夹，双击运行。
- zip 里 .app 旁边有个 portable.txt，这是绿色模式标记：数据（环境、内核）
  存在 .app 同目录的 data/ 里，整个文件夹拷走即迁移。
  不想要绿色模式就删掉 portable.txt，数据会改存到
  ~/Library/Application Support/CilantroTab。
- 首次打开若被系统拦（未签名应用），右键点应用选「打开」再确认一次；
  还不行就在终端执行：xattr -dr com.apple.quarantine CilantroTab.app 的路径

首次使用
--------
- 第一次启动会提示下载浏览器内核（约 140 MB，官方 148 版 dmg，
  程序会验 SHA256，来源不可信会自动换源），和安装 sing-box（代理组件，
  自动拉官方最新版）。两个都装好后即可新建环境使用。
- 导入内核包时选 .dmg 文件；导入 sing-box 时选 .tar.gz 文件（官方 Mac 包格式）。

与 Windows 版的关系
------------------
同一套代码、同一份环境数据格式；内核版本同为 148.0.7778.215，
指纹隔离行为一致（canvas 等伪造按种子生成，不关）。
