# MineLight 3.0.0

免费的 Minecraft 启动器。第一个带正式版本号和安装包的版本。

界面是用 Qt（PySide6）重写的，六页：**启动游戏 / 版本设置 / 下载 / 联机 / 设置 / 关于**。
支持 NeoForge / Forge / Fabric / Quilt 整合包安装、模组搜索与更新、版本隔离、
和 PCL 共存（PCL 建的实例标为只读，不会误删）。

## 下载

| 文件 | 大小 | 适合谁 |
| --- | --- | --- |
| `MineLight-Setup-3.0.0.exe` | 21.8 MB | **大多数人**。中文向导，装到当前用户目录，带开始菜单、桌面图标、卸载入口，不需要管理员权限 |
| `MineLight-3.0.0.exe` | 28.1 MB | 不想装东西，双击就跑。每次启动先解压到临时目录，比安装版慢 1.5 秒 |
| `MineLight-3.0.0-portable.zip` | 28.9 MB | 解压即用的目录版。启动最快，可以丢 U 盘带走 |

三个是同一份代码，功能完全一样，差别只在打包方式。

## 校验

```
MineLight-Setup-3.0.0.exe      19C6D5E06524914368707AB613CCA31A139AF56BBE3ADB2013C511A99C238BC9
MineLight-3.0.0.exe            25F0390A7D704ECF35C970C7461F2E70315CA2DD6312A8B3214A2390E558930A
MineLight-3.0.0-portable.zip   25022493AA4D751DB341C6EBFD9986BA17FFF3FFD02C5D841F9651814FB4F53C
```

Windows 上核对：

```powershell
Get-FileHash .\MineLight-Setup-3.0.0.exe -Algorithm SHA256
```

## 首次运行

没做代码签名，Windows SmartScreen 会拦一下：点「更多信息」→「仍要运行」。
个人开发者拿不到能过 SmartScreen 的证书，这不是文件有问题。

## 这版做了什么

- **体积砍了 38 MB**：绿色版 107.5 → 69.3 MB，单文件版 43.1 → 28.1 MB，安装包 30.3 → 21.8 MB
- **启动 4.0 秒**（绿色版 / 安装版），单文件版 5.5 秒
- **下载提速**：单线程改分段并发，同一版本实测 231.3 → 140.9 秒
- 中文安装向导、应用图标（六个尺寸）、exe 文件属性带版本号
- 一条命令发版脚本 `release.ps1`；8 个回归脚本入仓 `tests\`

细节见 `CHANGELOG.md`，打包与踩坑记在 `README-Qt.md`。

## 系统要求

- Windows 10 / 11，64 位
- 显卡驱动要提供 OpenGL（2012 年后的显卡基本都有）
- 想启动游戏还需要 Java：启动器会优先用游戏目录里的 `runtime\`，没有就在「版本设置」里指定 java.exe

## 已知问题

- 没有自动更新，换版本要手动替换 exe 或重装
- 极老的机器（显卡驱动不提供 OpenGL）会起不来，因为砍掉了软件渲染回退 `opengl32sw.dll`
- NeoForge 的 maven 源在部分网络下连不上（DNS 能解析但 443 超时），启动器会提示去设置里填 HTTP 代理
