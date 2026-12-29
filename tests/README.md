# 回归脚本

这些脚本原先随手写在 `%TEMP%` 里，2026-12-29 收进仓库。源码根改成靠
`__file__` 自己推算，不再绑定某一台机器的绝对路径。

## 一键跑

```powershell
.\tests\run_tests.ps1          # 快组，约 12 秒
.\tests\run_tests.ps1 -Gui     # 加上六页 UI 遍历（需要真实桌面，会真的弹窗）
.\tests\run_tests.ps1 -Net     # 再加上联网与下载源测速
```

输出落在 `tests\_out\<脚本名>.log`，`_out` 是临时目录，不进版本库。

判定口径：脚本退出码非 0，或者用例统计里出现失败项，都算没通过。
`run_tests.ps1` 退出码 1 表示有失败，方便接 CI。

## 各脚本干什么

| 脚本 | 覆盖 | 怎么看结果 |
| --- | --- | --- |
| `audit_bug.py` | AST 扫常见错误模式：`open()` 缺 encoding、`is` 比字面量、`except` 直接 pass、未定义名 | 启发式扫描，报几百条属正常。`launcher.py` 是旧 Tk 版，条目不用管；重点看 `qt\main.py` 和 `minelight\` |
| `bug_smoke.py` | 67 例对抗输入：路径穿越、坏 JSON、坏 zip、坏 jar、超长名、空值、非法 i18n 键 | 全 `ok: true` 才算过。期望被拦下的用例用 `case_raises`（抛对异常才算过） |
| `rt_test.py` | 25 项配置读写往返 + 三种语言切换 | 全 `pass: true` |
| `duck_trav.py` | Zip Slip：恶意 zip 解压后有没有文件越出目标目录 | 打印 `C:/PWNED_abs.txt 存在: False` 才对 |
| `close_probe.py` | 下载/安装进行中关窗是否被拦下 | JSON 里 `安装中_被拦下: true` |
| `ui_all_ro.py` | 六页全切 + 每页按钮遍历 + 控件遍历 + 下载六 tab，只读 | 末尾 `failed 0 exceptions 0` |
| `ui_all_rw.py` | 写操作 30 步：改设置、建实例、删实例等，全部在临时目录里 | 同上 |
| `ui_all_net.py` | 联网 + 下载源测速 | 同上 |

## 注意

- `ui_all_*` 和 `close_probe` 会真的把窗口弹出来并模拟点击，跑的时候别动键鼠。
- `bug_smoke.py` 顶部的 `REAL = D:\V1.5\.minecraft` 只被 `list_all` / `scan` /
  `is_installed` / `load` 这类只读函数拿去当参数，不会往真实游戏目录写东西。
  换机器时改成自己的游戏目录；不存在就自动跳过那几条 `[真机]` 用例。
- `audit_bug.py` 的「报了多少条」不等于 bug 数，它是按模式匹配的。真正的
  逻辑问题靠 `bug_smoke.py` 和 `rt_test.py`，那两个是有断言的。
- 这些脚本都是直接 import `qt\main.py` 里的类来测的，所以测的是当前源码，
  不是打包后的 exe。要验 exe 得用截图那套（见 README-Qt.md）。
