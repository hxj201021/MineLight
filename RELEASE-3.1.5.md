## MineLight 3.1.5

这一版只做一件事：让远程更新在国内网络下真的能用。

### 为什么改

3.1.3 的更新源是 GitHub Release 的 `latest.json`。实测本机对 `github.com` 的 TLS 握手只有大约一半能成，`raw.githubusercontent.com` 完全不通，于是打包好的 exe 自动检查更新时会**静默失败**——既不提示、也不写任何日志，看起来像「更新功能没做」。

### 改了什么

- 更新源从一个变成两个，**并行**问：**jsDelivr CDN**（`cdn.jsdelivr.net/gh/…/latest.json`）在前，**GitHub Release** 在后
- 哪个源返回的版本号更大就用哪个——jsDelivr 对分支文件有缓存（约十几小时），发布瞬间可能还是旧版，这时 GitHub 那边的新版本会胜出
- 两个都失败才算失败，日志里逐个列出每个源各自的失败原因，不再「什么都不说」
- 「关于」页和「设置 → 更新」页的检查结果显示同上，不再出现一处能显示、另一处报错的情况
- 设置里自己填的更新源仍然优先，填了就排在最前面试

### 下载

| 形态 | 文件 | 适合 |
| --- | --- | --- |
| 安装版 | `MineLight-Setup-3.1.5.exe` | 日常用，带开始菜单、桌面图标、卸载器 |
| 单文件版 | `MineLight-3.1.5.exe` | 拷 U 盘 / 扔桌面就能跑 |
| 便携压缩包 | `MineLight-3.1.5-portable.zip` | 解压即用，解出来是 `MineLightQt\` 整个目录 |

### 校验（SHA256）

- `MineLight-Setup-3.1.5.exe` — `E01CF627580CEAFC4A621B0BC617DC7C9EBE3DC0BA061BD5B4A5300FDF20AB31`
- `MineLight-3.1.5.exe` — `89D978812BFF90FBE9DF9E05A1772DF72F28ADE8B7AD9761ABA74FBE653A9249`
- `MineLight-3.1.5-portable.zip` — `0EDF563C2181B8A4E2E386223508B2D0106DE7C96CB329A8E773574F02198361`

### 回归

6 个测试脚本全绿：静态扫描 / 对抗输入 67 / 配置往返 34 / 更新 32 / 全功能巡检 156。

### 已知问题

- jsDelivr 对分支文件有缓存，刚发版时 CDN 可能还是上一版；靠「取版本号更大者」兜住，最坏晚几小时
- 安装版默认装到 `%LOCALAPPDATA%\Programs\MineLight`，别装到 Program Files（配置写不进去）
