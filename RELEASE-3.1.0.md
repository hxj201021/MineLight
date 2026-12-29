# MineLight 3.1.0

免费的 Minecraft 启动器。这版加了**更新检查**：启动后静默查一次，有新版弹窗告诉你，
点一下就打开下载页。

界面是 Qt（PySide6），六页：**启动游戏 / 版本设置 / 下载 / 联机 / 设置 / 关于**。
支持 NeoForge / Forge / Fabric / Quilt 整合包安装、模组搜索与更新、版本隔离、和 PCL 共存
（PCL 建的实例标为只读，不会误删）。

## 下载

| 文件 | 大小 | 适合谁 |
| --- | --- | --- |
| `MineLight-Setup-3.1.0.exe` | 21.9 MB | **大多数人**。中文向导，装到当前用户目录，带开始菜单、桌面图标、卸载入口，不需要管理员权限 |
| `MineLight-3.1.0.exe` | 28.1 MB | 不想装东西，双击就跑。每次启动先解压到临时目录，比安装版慢 1.5 秒 |
| `MineLight-3.1.0-portable.zip` | 28.9 MB | 解压即用的目录版。启动最快，可以丢 U 盘带走 |

三个是同一份代码，功能完全一样，差别只在打包方式。

## 校验

```
MineLight-Setup-3.1.0.exe        4C599C49B3853B76E4D5A86FDA10D60FA2C68368B950DB17A979FB8C7ACA3B82
MineLight-3.1.0.exe              62E634F6CAF6C082F572BA7BB6EA3813CC2B47262E20CCDF015247689F5B03BC
MineLight-3.1.0-portable.zip     C6982870BD59B0687627EE9A87B5A7EC6A32A3A320C4B6C109CFA76BDA94C566
```

Windows 上核对：

```powershell
Get-FileHash .\MineLight-Setup-3.1.0.exe -Algorithm SHA256
```

## 首次运行

没做代码签名，Windows SmartScreen 会拦一下：点「更多信息」→「仍要运行」。
个人开发者拿不到能过 SmartScreen 的证书，这不是文件有问题。

## 这版做了什么

- **更新检查**：启动 3.5 秒后静默查一次更新源（24 小时内不重复），有新版弹窗显示
  版本变化、发布时间、体积、SHA256 前 12 位和更新说明，按钮是「跳过这个版本 / 稍后 / 前往下载」。
  关于页有「检查更新」按钮和状态行，设置页新增「更新」分组（开关、更新源、「立即检查」）。
- **只检查、不自动装**：下载和替换仍由你来做。运行中的 exe 锁着自己，Windows 上没法原地替换，
  真做自动更新得有代码签名加一套替换流程，中途断电就是半截安装。
- 更新源两种格式都认：一份 `latest.json`，或 GitHub Releases API 的 `/releases/latest`。
  没配更新源就完全不检查，界面和日志都安静。
- 修了回归脚本里 4 条签名写错的用例，fast 组 128 例全过（新增 27 例更新相关）。

体积和上一版持平：绿色版 69.4 MB、单文件 28.1 MB、安装包 21.9 MB。启动仍是 4.0 秒。

细节见 `CHANGELOG.md`，更新源怎么准备见 `README-Qt.md` 的「远程更新」一节。

## 系统要求

- Windows 10 / 11，64 位
- 显卡驱动要提供 OpenGL（2012 年后的显卡基本都有）
- 想启动游戏还需要 Java：启动器会优先用游戏目录里的 `runtime\`，没有就在「版本设置」里指定 java.exe

## 已知问题

- 没有代码签名，SmartScreen 会提示未知发布者
- 不自动下载安装更新（见上）
- 极老的机器（显卡驱动不提供 OpenGL）会起不来，因为砍掉了软件渲染回退 `opengl32sw.dll`
- NeoForge 的 maven 源在部分网络下连不上（DNS 能解析但 443 超时），启动器会提示去设置里填 HTTP 代理

## 怎么让更新检查生效

发布时把 `dist_setup\latest.json` 里的 `url` 改成这个安装包的直链，跟安装包一起上传，
再把仓库地址填进设置 → 更新（或者写进 `qt\main.py` 的 `UPDATE_DEFAULT_URL` 后重新打包）。
