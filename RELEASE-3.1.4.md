## MineLight 3.1.4

这一版只做一件事：让远程更新在国内网络下真的能用。

### 为什么改

3.1.3 的更新源是 GitHub Release 的 `latest.json`。实测本机对 `github.com` 的 TLS 握手只有大约一半能成，`raw.githubusercontent.com` 完全不通，于是打包好的 exe 自动检查更新时会**静默失败**——既不提示、也不写任何日志，看起来像「更新功能没做」。

### 改了什么

- 更新源从一个变成两个，按顺序试：**jsDelivr CDN**（`cdn.jsdelivr.net/gh/…/latest.json`）在前，**GitHub Release** 在后
- 哪个源返回的版本号更大就用哪个——jsDelivr 对分支文件有缓存（约十几小时），发布瞬间可能还是旧版，这时 GitHub 那边的新版本会胜出
- 两个都失败才算失败，日志里逐个列出每个源各自的失败原因，不再「什么都不说」
- 「关于」页和「设置 → 更新」页的检查结果显示同上，不再出现一处能显示、另一处报错的情况
- 设置里自己填的更新源仍然优先，填了就排在最前面试

### 下载

| 形态 | 文件 | 适合 |
| --- | --- | --- |
| 安装版 | `MineLight-Setup-3.1.4.exe` | 日常用，带开始菜单、桌面图标、卸载器 |
| 单文件版 | `MineLight-3.1.4.exe` | 拷 U 盘 / 扔桌面就能跑 |
| 便携压缩包 | `MineLight-3.1.4-portable.zip` | 解压即用，解出来是 `MineLightQt\` 整个目录 |

### 校验（SHA256）

- `MineLight-Setup-3.1.4.exe` — `9C916F924F705DBC5E9F70355BC04CE12C87E3EE268CA4273C245230E1444F3D`
- `MineLight-3.1.4.exe` — `D9C8532991AA3B9CC9E4C84C66FF12B008146E2A6A2044111F3917451ED0FD1B`
- `MineLight-3.1.4-portable.zip` — `8E019BD996F1443256986783B5DFFF57F868AFBCA5AF426B45545C865026104E`

### 回归

6 个测试脚本全绿：静态扫描 / 对抗输入 67 / 配置往返 34 / 更新 32 / 全功能巡检 156。

### 已知问题

- jsDelivr 对分支文件有缓存，刚发版时 CDN 可能还是上一版；靠「取版本号更大者」兜住，最坏晚几小时
- 安装版默认装到 `%LOCALAPPDATA%\Programs\MineLight`，别装到 Program Files（配置写不进去）
