# MineLight

一个用 Python + Qt（PySide6）写的 Minecraft 启动器，自己做来日常用的，界面和操作尽量对标 PCL2。
和 PCL 共存：PCL 建的实例照常在 MineLight 里列出、启动；PCL 的实例目录只读不改，删版本要回 PCL 删。

![version](https://img.shields.io/badge/version-3.1.7-brightgreen)
![python](https://img.shields.io/badge/python-3.13-blue)
![Qt](https://img.shields.io/badge/Qt-PySide6%206.12-informational)

![深色主题](docs/screenshots/dark.png)
![浅色主题](docs/screenshots/light.png)

## 功能

- **版本管理**：读 `.minecraft/versions` 下的全部实例（含 PCL 建的整合包），识别 Forge / NeoForge / Fabric / Quilt / OptiFine，显示模组数、上次游玩时间；版本隔离删除会连带删该版本的存档与 `mods`。
- **下载安装**：Mojang 官方清单（900+ 版本，含快照）、Fabric / Quilt / NeoForge / Forge 加载器、整合包（Modrinth / CurseForge，含 zip 导入）、资源包、光影、模组；官方源与镜像源可选，带代理设置和「测一下速」。
- **模组管理**：拖 jar 进窗口即装到当前版本；模组列表可批量启用 / 禁用 / 删除；Modrinth 在线搜索带中文名和图标；模组 / 整合包更新检测。
- **启动**：内存、JVM 参数、窗口尺寸可调；自动找 Java（Mojang 运行时布局直配，含 Java 8 / 17 / 21 / 25）；进游戏默认简体中文；启动动画 + 快捷启动（`--quick`，桌面快捷方式双击直接进游戏）。
- **崩溃分析**：读 `logs/latest.log` 与 crash-report，按特征归因（缺 Java、模组冲突、内存不足、显卡纹理上限等），给可读结论而不是一堆堆栈。
- **其它**：浅色 / 深色主题（深色下蓝色统一改绿色）、整窗背景图与全透明面板、离线 / 微软账号、服务器状态 ping、存档管理、远程更新检查（`latest.json`）。

## 下载

到 [Releases](https://github.com/hxj201021/MineLight/releases) 里拿：

| 形态 | 文件 | 适合 |
| --- | --- | --- |
| 安装版 | `MineLight-Setup-3.1.7.exe` | 日常用，带开始菜单、桌面图标、卸载器 |
| 单文件版 | `MineLight-3.1.7.exe` | 拷 U 盘 / 扔桌面就能跑（首次启动要解压，慢约 1.5 s） |
| 便携压缩包 | `MineLight-3.1.7-portable.zip` | 解压即用，解出来是 `MineLightQt\` 整个目录 |

配置写在 exe 旁边（`config.json`），别塞进 `Program Files`，放桌面 / 文档 / U 盘都行。

## 从源码跑

```powershell
# Python 3.13 + PySide6 6.12
pip install PySide6 Pillow
python qt\main.py            # 正式启动
python qt\main.py --quick    # 快捷启动：直接用最近在玩的版本进游戏
```

打包（PyInstaller，Windows）：

```powershell
.\build_qt.ps1     # onedir 绿色目录版
.\build_exe.ps1    # onefile 单文件版
.\release.ps1      # 全量：绿色版 + 单文件 + 安装包 + zip + latest.json
```

## 目录结构

```
qt\main.py            主界面，单文件 Qt（约 5000 行）
minelight\            后端包：安装 / 启动 / 模组 / 下载 / 崩溃分析 / 翻译……
launcher.py           Tk 旧版（2.1.1，保留但不再加功能，见 README-tk-legacy.md）
installer.iss         Inno Setup 安装包脚本
MineLightQt.spec      PyInstaller 打包配置（含体积裁剪过滤表）
tests\                回归脚本：静态扫描、对抗输入、配置往返、全功能巡检……
```

## 说明

- 只从 Mojang 官方 CDN、Forge / NeoForge / Fabric / Quilt 官方 Meta、Modrinth 与 CurseForge 公开接口拉文件（国内可切镜像），不附带、不分发游戏本体。
- 与 Mojang / 微软无关联；离线模式仅方便启动自己已购买的游戏。
- 详细文档见 [README-Qt.md](README-Qt.md)，版本变更见 [CHANGELOG.md](CHANGELOG.md)，Tk 旧版文档见 [README-tk-legacy.md](README-tk-legacy.md)。


