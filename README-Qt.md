# MineLight Qt 版说明

界面从 Tkinter 换成 PySide6（Qt），做法是**每块面板单独染一块「背后壁纸的模糊+压暗」贴图**，而不是给整窗压一层薄纱——所以卡片上能真看到壁纸的色块轮廓，文字对比度靠每块面板单独算亮度来保。

- 版本号：**3.1.8**。Qt 版从这一版起用自己的号，一处定义在 `qt\main.py` 的 `APP_VERSION`，界面左上角、关于页、exe 文件属性、安装包版本号读的都是同一个数。Tk 版仍是 2.1.1，两边互不影响，`config.json` 格式继续共用。
- 三种形态：安装版 `MineLight-Setup-3.1.8.exe`（Inno Setup）、单文件版 `MineLight-3.1.8.exe`（onefile，28.1 MB）、绿色目录版 `MineLightQt.exe` + `_internal`（onedir）
- 源码：`MineLight\qt\main.py`（单文件 + 复用 `minelight\` 后端包）

## 三种形态（2026-12-28 晚新增）

同一份代码产出三个能直接用的东西，各管一摊：

| 形态 | 文件 | 体积 | 启动 | 适合 |
| --- | --- | --- | --- | --- |
| 安装版 | `dist_setup\MineLight-Setup-3.1.8.exe` | 21.9 MB | 4.0 s | 发给别人；带开始菜单、桌面图标、卸载器 |
| 单文件版 | `dist_portable\MineLight-3.1.8.exe` | 28.1 MB | 5.5 s（首次要解压） | 拷 U 盘、扔桌面就能跑 |
| 便携压缩包 | `dist_portable\MineLight-3.1.8-portable.zip` | 28.9 MB | 解压后同绿色版 | 分享用，解出来是 `MineLightQt\` 整个目录 |
| 绿色目录版 | `dist_qt\MineLightQt\MineLightQt.exe` + `_internal` | 69.4 MB | 4.0 s | 自己改代码反复替换；现在部署目录里跑的就是它 |

**安装版装在 `%LOCALAPPDATA%\Programs\MineLight`，故意不装 Program Files。** 不是偷懒：启动器跟 PCL 一样把 `config.json` 和 `cache\` 放在 exe 旁边，Program Files 对普通用户只读，装进去以后「设置」改一项就写不进去、重启即丢——正好是上一轮修过的那个 bug。装到用户目录本来就可写，还不弹 UAC，双击就装完。

安装版另外带：开始菜单项（含「卸载 MineLight 启动器」）、可选桌面快捷方式、「应用和功能」里的卸载入口（`AppId` 固定，新版本直接覆盖升级）。卸载时连 `config.json` 和 `cache\` 一起清。

单文件版是 PyInstaller onefile：每次启动把 69 MB 依赖解到 `%TEMP%\_MEIxxxxx`，所以比 onedir 慢 1.5 秒（实测 5.5 s vs 4.0 s），退出时 PyInstaller 自己清。**配置写在 exe 旁边**，别塞进 Program Files，放桌面 / 文档 / U 盘都行。

发版不用手敲命令了：`.\release.ps1` 一条走完（见最后「重新打包」）。

## 体积瘦身（2026-12-31）

107.5 MB / 170 个文件 → **69.4 MB / 65 个文件**，砍掉 38.2 MB。靠的是 `MineLightQt.spec` 里两份过滤表（`a.binaries` 按文件名、`a.datas` 按路径），命令行参数做不到这件事。

| 砍掉的 | 体积 | 为什么能用不上 |
| --- | --- | --- |
| `PySide6\opengl32sw.dll` | 19.7 MB | Qt 拿不到硬件 OpenGL 时的软件渲染回退。这台机器是 Intel HD 4600 / OpenGL 3.2，走硬件 |
| `PIL\_avif.*.pyd` | 7.5 MB | AVIF 解码器。壁纸和封面只用 jpg / png / webp |
| `PySide6\translations` 里 98 个语种 | 6.6 MB | 只留 `qtbase_zh_CN.qm`。代码里 `tr.load("qtbase_zh_CN", …)` 只加载这一个 |
| `Qt6Network.dll` + `QtNetwork.pyd` | 2.7 MB | 全文件 grep `QtNetwork\|QNetwork` 零命中，联网全走后端 `urllib` |
| `qtiff.dll` | 1.0 MB | TIFF 图片插件。壁纸/封面/图标都不会是 TIFF |

砍完实测启动 **4.0 s**，和砍之前一模一样；界面、壁纸透底、中文按钮（安装新版本 / 启动游戏 / 删除版本）都正常——反过来说明这五项确实没被用到。

**没有用 UPX**：这台机器装着 360，UPX 压过的 exe 容易被判可疑，而且 Qt 的 DLL 压完收益不到 10%。

**代价**：显卡驱动完全不提供 OpenGL 的老机器（XP 时代集显之类）会起不来。真遇到就换回 2.x，或者把 spec 里 `_DROP_BINARIES` 中的 `opengl32sw.dll` 一行删掉重新打包。

## 发布物料与测试入仓（2026-12-31）

除了三个产物，这轮还补了「能复现」需要的东西：

- `release.ps1` —— 一条命令发版：校验三处版本号 → onedir → onefile → 便携 zip → 安装包 → 打印体积与 SHA256。版本号没改齐会直接拦住，不会打出互相打架的包。
- `CHANGELOG.md` —— 3.0.0 起的版本记录，含体积明细和实测性能数字。
- `RELEASE-3.0.0.md` / `RELEASE-3.1.7.md` / `RELEASE-3.1.8.md` —— GitHub Release 页面的中文文案（下载怎么选、怎么校验、SmartScreen 怎么处理）。
- `tests\` —— 8 个回归脚本 + `run_tests.ps1`。原先散在 `%TEMP%` 里、路径写死，现在源码根靠 `__file__` 自己算。`.\tests\run_tests.ps1` 跑快组约 12 秒，`-Gui` 加六页遍历，`-Net` 加联网测速。细节见 `tests\README.md`。

顺带修了 `tests\bug_smoke.py` 里 6 条错用例：其中 4 条是安全校验正常拦下了、却被旧写法记成「失败」（新增 `case_raises`，断言必须抛异常才算过），另 2 条调的函数签名早就变了（`dropfiles.handler` 这个属性不存在、`save_from_zip` 少传 `cache_dir`）。修完 67 例全过。

## 远程更新（2026-12-31）

只检查版本，不自动下载、不动文件。三个入口：关于页「检查更新」按钮 + 版本号下面那行状态；
设置页「更新」分组（开关 / 更新源 / 立即检查）；启动 3.5 秒后静默查一次（24 小时内不重复）。

### 更新源怎么准备

一份 `latest.json`，最小两项就够：

```json
{"version": "3.1.8", "url": "https://example.com/MineLight-Setup-3.1.8.exe"}
```

可选 `date` / `notes` / `size` / `sha256`：`size` 用来显示体积，`notes` 进弹窗正文（最多 1200 字）。也直接认 GitHub Releases API —— 更新源填 `https://api.github.com/repos/<owner>/<repo>/releases/latest`，读的是 `tag_name` + `html_url` + `body`，不用自己维护文件。

`release.ps1` 每次发版会在 `dist_setup\latest.json` 生成一份带 size / sha256 的，说明文字自动从 `CHANGELOG.md` 当前版本那段抓（列表项连跨行接完，截到 600 字）。

三种发版姿势：

```powershell
.\release.ps1                                                   # 全打包，url 留 OWNER/REPO 占位
.\release.ps1 -UpdateUrl 'https://…/MineLight-Setup-3.1.8.exe'  # 全打包，url 直接写死
.\release.ps1 -ManifestOnly -UpdateUrl 'https://…' -Notes '…'   # 不打包，只重写 latest.json
```

第三种最常用：安装包已经打好了、只是换了个下载地址（或要改更新说明），一条命令改完，不用等 8 分钟重新打包。`-Notes` 不填就用 CHANGELOG 抓的那份。仓库根的 `latest.json.example` 也可以照抄。

### 填到哪儿

- **单个用户**：设置 → 更新 → 更新源，粘 URL，回车保存（顺手清掉跳过记录和 24 小时计时）。
- **所有人默认**：把地址写进 `qt\main.py` 的 `UPDATE_DEFAULT_URL` 再打包，用户不用手填。

留空 = 完全不检查，界面和日志都安静，老 `config.json` 缺 `update` 键也照常起。

### 行为细节

| 情况 | 结果 |
| --- | --- |
| 版本更高 | 弹窗（版本、发布时间、体积、SHA256 前 12 位、说明），日志记一条 |
| 同版本 / 更低 | 不弹；手动检查时日志写「已是最新版本」 |
| 24 小时内查过 | 自动检查直接跳过，手动随时可查 |
| 点「跳过这个版本」 | 记下版本号，自动检查不再提，手动仍会弹 |
| 坏 JSON / 缺字段 / 404 | 不弹不崩，手动检查时日志给原因 |
| 地址不是 http(s) | 设置页拒收；弹窗里的下载地址不是 http(s) 也不打开 |

版本号按段比数字：`v3.1` 当 `3.1.0`、`3.1.0-beta2` 当 `3.1.0`，支持到四段（`3.0.0.1`）。

## 版本自检 + 模组依赖体检（3.1.6 / 3.1.7）

快捷操作卡片最下面的「版本自检（检查文件完整性）」，对标 PCL 的「检查游戏完整性」，
只读检查、不改文件，缺的能一键补：

| 查什么 | 依据 | 缺了算 |
| --- | --- | --- |
| 版本描述 json | `versions\<版本>\<版本>.json` 能不能读、能不能解析 | error |
| 客户端 jar | 版本 json 里的 `downloads.client`（大小也对一遍） | error |
| 依赖库 | libraries 按 rules 过滤后的 artifact + natives 分类器（`${arch}` 替换） | error |
| 资源索引 + 资源文件 | `assets\indexes\<id>.json` 逐个数 objects（5149 个约 1.9 s） | warn |
| log4j 配置 | `logging.client.file` | warn |
| Java 运行时 | 设置里指定的优先，没填才去 `runtime\` 里翻 | warn |

3.1.7 起同一个对话框里还会体检模组（`minelight\modcheck.py`）：

| 查什么 | 做法 | 算 |
| --- | --- | --- |
| 前置模组缺没缺 | 读 fabric.mod.json / mods.toml / neoforge.mods.toml / mcmod.info 的 depends | error（required）/ 不报（optional，只计数） |
| 依赖版本范围 | Maven 区间 `[1.20,1.21)`、比较符 `>=1.20 <1.21`、通配 `1.20.x`、`~` `^` `||` | error |
| 声明的不兼容 | Fabric 的 `breaks`、NeoForge 的 `type="incompatible"` | error |
| 模组和本版本 MC 对不对得上 | `depends.minecraft` vs 实例的 MC 版本 | error |
| 模组要求的加载器版本 | `depends.fabricloader` / `forge` / `neoforge` vs 实例加载器版本 | warn |
| 同一个 modid 两份、jar 读不了 | 文件名 + zip 打开 | error / warn |

两个「不算缺」的坑也认了：`provides`（cloth-config 提供 cloth-config2、balm 提供 balm-fabric）、
嵌套 jar（fabric-api 一个包里装着 53 个 API 子模块，NeoForge 的 jarjar 外壳包）。
真实整合包实测：咒术回战 9 模组 33 条依赖、神秘复苏 75 模组 269 条依赖，都在 1 秒左右跑完。

## 3.1.8 体检修的一批问题

3.1.8 没加功能，全是修 bug 和去重（细节见 `CHANGELOG.md`）。几条值得记住的：

- **版本独立设置**：合并规则落在后端 `launch.options_from(cfg, version_id)`，界面只调它。
  以后再想加「版本级」的设置项，改这一个函数就行，别在界面里另写一套 `CFG` 读取。
- **文件系统工具**：`dir_size` / `rmtree` / `read_lines` / `write_lines` 统一在
  `minelight\fsutil.py`，删目录一律走 `fsutil.rmtree`（onexc/onerror 双兼容 + chmod 重试），
  别再各模块复制一份。
- **隔离目录判定**：统一用 `instances.active_dir(game_dir, version_id, isolated=None)`，
  自检和「打开游戏目录」都走它。
- **镜像测速失败有 180 秒冷却**（`net.BENCH_FAIL_TTL`），断网时不会每个资源都重测一遍。

## 崩溃归因（3.1.7 接进界面）

游戏非正常退出后，启动器自己读一次崩溃报告（没有报告就看 `latest.log` 末尾），认出原因就
往日志区贴两行，并给出处置办法：

```
[05:06] 游戏异常退出（代码 1），完整输出在 logs\latest.log。
[05:06] 从 崩溃报告 里看，最可能的原因是：内存不够（java.lang.OutOfMemoryError: Java heap space）
[05:06]   · 内存不够：设置 → 性能里把最大内存调大（整合包一般 4–6 GB），或先少装几个模组。
```

- 只读本地文件，不联网、不改任何东西；报告几百 KB，放在后台线程读。
- 规则表 12 条（`minelight\crash.py` 的 `RULES`），每条都有对应建议（`ADVICE`）；
  `crash._selfcheck()` 会列出「有规则没建议」的 id，巡检脚本拿它兜底。
- 认不出来就什么也不说，不拿「暂未发现原因」占地方。
- 顺手修了 Java 版本分档：1.20.5 起（含 1.20.6 / 1.21 / 26.x）要 **Java 21**，之前被误判成 17。

## 六页状态

| 页面 | 状态 | 说明 |
| --- | --- | --- |
| 启动游戏 | ✅ 完整 | 版本列表（原版/整合包/各加载器，PCL 版本只读标记）、搜索、详情、启动、拖 jar 装 mod、模组管理、整包管理、游戏目录、删除版本（连本版本的 mods/存档一起删，PCL 实例拒绝，带确认框） |
| 版本设置 | ✅ 完整 | 内存、Java、窗口尺寸、版本隔离开关 |
| 下载 | ✅ 完整 | 六个子页：游戏本体 / 模组 / 整合包 / 资源包 / 光影 / 已装管理；四类加载器真装、整合包真装、模组真装（自动带前置）；模组与整合包列表带中文名、中文简介和封面图标 |
| 联机 | ✅ 完整 | 服务器列表、延迟测速、直接连接（hypixel 这类正版服离线号会 401，属正常） |
| 设置 | ✅ 完整 | 游戏、下载（源选择 + 代理 + 测一下速）、外观（主题/缩放/壁纸热切换/压缩/虚化）、启动器行为（音效/关闭确认/收起日志/启动动画）、主页公告 |
| 关于 | ✅ 完整 | 版本信息、致谢、链接 |

几处易用性：启动页「+ 安装新版本」直接切到下载页的「游戏本体」；设置 → 下载设置里有代理框和「测一下速」（后台各拉 1.5MB 比官方源/镜像源）；侧栏「切换账号」可以换离线用户名（输名字即生成新 UUID，跟 PCL 的离线登录一个意思）。

## 全量体检与修复（2026-12-28 晚）

把六页所有按钮/输入框/下拉框逐个跑了一遍（只读 108 步、写操作 30 步、联网 59s 一套），加上后端 27 个模块的函数级调用，得到下面这些结论。

**修掉的 bug**

| 问题 | 现象 | 修法 |
| --- | --- | --- |
| 壁纸配置是字符串时崩 | 老 config 里 `wallpaper` 存的是一个路径字符串，调压缩/虚化滑块抛 `TypeError: 'str' object does not support item assignment`，设置页整页建不出来 | 新增 `_wall_conf()` 统一成 dict（字符串→`{"path": …}`，补默认 dim/blur），壁纸相关 7 处全改走它 |
| 版本隔离「说一套做一套」 | 版本设置页的隔离状态一律显示「已开启」，而启动时按目录/标记判断，界面和实际启动用的目录不是一回事 | 状态改成拿实际目录和 `game_dir` 比路径；`_active_game_dir` 开了隔离就返回版本目录（首次启动让它自己建） |
| 壁纸滑块不落盘 | 拖完压缩/虚化，重开启动器回到旧值 | `_on_wall_tuning` 末尾补 `save_config()` |
| 翻译带尖括号标记 | 列表中偶尔出现 `<g id="1070">★</g>钠` 这种字样（MyMemory 接口的占位标签） | `translate._tidy` 先剥掉 `<g id="…">` 一类标签再收拾标点，老缓存读入时也会被清一遍 |
| 启动页四个快捷按钮只打日志 | 「版本设置 / 模组管理 / 整合包 / 游戏目录」点了只写一行「还没搬到 Qt 版」 | 分别接真跳转；新增 `_goto_download()` / `_open_game_dir()`，`_goto_install()` 改成复用前者 |

**补上的功能**

- **拖放**：以前只有提示卡写着「拖 .jar 进窗口就装」，代码里一个 `dropEvent` 都没有。现在 `setAcceptDrops(True)`：`.jar` 装进当前版本的 mods，`.mrpack` / 整合包 zip 自动切到「整合包」子页开装。
- **模组管理「添加模组…」**：原来只能启用/禁用/删除，没有添加入口。

**删掉的冗余代码**

- 重复定义的 `_escape()`（两处内容完全一样，后者覆盖前者）；
- 未使用的 `import subprocess`；
- `_build_placeholder()`（六页全实现后永不执行的占位页）与快捷操作里的死分支；
- `_isolation_hint()`（返回「版本隔离」四个字却被当成过滤计数提示，语义不通）。

精简后 `qt\main.py` 4,764 行 / 196.8 KB，`py_compile` 通过，静态审计只剩 `__future__.annotations` 一条误报（编译指令，不能删）。

**顺手确认没问题的**：Mojang 936 个版本清单、Modrinth 四类搜索（模组 / 整合包 / 资源包 / 光影）、服务器 ping（死地址返回 `timed out`）、下载源测速（官方 0.43 MB/s · 镜像 0.11 MB/s）、真实装 Fabric（1.20.1 + loader 0.20.1，231s 装完 3600 个资源 + 64 个库）、六页浅深双主题渲染、切主题后无残影。

## 全代码 bug 体检（2026-12-28 深夜）

这轮不看界面，专看代码：28 个文件 20,020 行全部过 `py_compile`（零警告）、AST 静态扫描、63 例对抗性输入试探（坏 level.dat / 坏 NBT / 非 zip / 脏 URL / 怪版本号）、25 项读写往返比对，再叠上三套 UI 回归。

**修掉的 4 个真 bug**

| # | 问题 | 严重度 | 修法 |
| --- | --- | --- | --- |
| 1 | 整合包解压可越界写文件（Zip Slip） | **安全** | `modpack._safe_extract` 原来只按 `/` 切分判 `..`。Windows 上 WinRAR / 7-Zip / 资源管理器打的包，条目名常写成 `overrides/..\..\..\evil.txt`，整段不含 `/`，检查直接放行，`os.path.join` 把文件写到游戏目录外面。实测这类条目能真的落在 `game\..\..\..\` 的位置。改成先统一分隔符、剔掉空段与 `.`，再用 `abspath + commonpath` 确认真实落点必须在目标目录内（照 `worlds._safe_extract` 那套正确写法），跨盘符也拒 |
| 2 | 「游戏语言」和「启动动画」开关重启即丢 | **功能** | `Config.load()` 只保留登记在 `DEFAULTS` 里的键，而界面写的是 `game_language`、`launch_anim`，`DEFAULTS` 里压根没有这两个键——每次启动读盘时被静默丢弃。也就是说「设置 → 进游戏默认简体中文」和「启动动画开关」设了等于没设。补进 `DEFAULTS`（`zh_cn` / `True`，与界面取默认值一致） |
| 3 | 安装中关窗口没有任何提示 | **数据** | `closeEvent` 只存翻译缓存就退出。下载/安装跑到一半关闭 → 半成品版本目录（json 在、jar 没下完）留在磁盘，之后启动报错只能重装。现在检测「安装进行中 / 游戏运行中」，弹「仍然退出 / 先不退出」，默认停在「先不退出」 |
| 4 | 空名建实例 | 体验 | `instances.create("")` 会建出 `name` 为空串的实例，列表里一条空白项、没法认。改成名字为空回退到目录名，同时把 `created` 从空串补成时间戳（原来永远是空） |

**确认没问题的**（都实测或逐行看过）

- `worlds._safe_extract`（备份还原）本来就挡得住反斜杠越界，`remove_version` / `rename_version` / `_clear_managed` 都有 `abspath + commonpath` 或 `..` 拒绝；`_safe_instance_dir`、`shaders._safe_name` 也都拒穿越。
- 启动命令是列表传参（`Popen(list)`），路径带空格/中文/反斜杠不会被拆坏；`--language` 有 1.11 以下版本判断，1.8~1.10 不会因未知参数崩。
- `open()` 全文都带 `encoding`（含 `errors="replace"`），中文 Windows 不会按 GBK 读崩。
- `read_json` 的调用点都包 `(OSError, ValueError)`，版本 json 损坏只会回退联网重取。
- 下载器重试时重复计入的字节被 `min(bytes, total)` 兜住，进度条不会超过 100%；失败补下两轮结构正确。
- Qt 信号全在 `__init__` 里连一次，没有重复连接；所有 `threading.Thread` 的 worker 只发 `sig_*` 信号，不直接碰控件。
- `_dl_installing` 全局锁：成功走 `_installed`、失败走 `_install_failed`，两条路都复位，不会出现「按钮永久点不动」。
- 资源包 / 光影的 `options.txt` 读写键名、大小写、`.disabled` 后缀处理一致，启停往返正确；存档「恢复」默认不覆盖现有同名存档，改为 `世界名-恢复-时间戳`。

**留作已知行为（不算 bug）**：`parse_address("§aHost§r:25565")` 会把颜色码一起当主机名（MC 地址本不该带 `§`，且 ping 前会失败提示）；`mods.install` 对坏 jar 不校验内容（与 PCL 行为一致，放进去由游戏自己判）。

## 模组 / 整合包列表的中文名与封面图

Tk 版列表里的中文名、中文简介和图标，靠 `minelight\translate.py`（名称/简介译成中文）和 `minelight\thumbs.py`（拉 Modrinth 图标并转 PNG）两个后端模块。**Qt 版一开始只搬了列表和下载逻辑，没接这两个模块**，所以刚迁完的 Qt 版列表只剩英文标题、也没有图标——看起来像"功能丢了"，实际是接线漏了。

现在的做法（`DlTab.decorate()`，模组页和整合包页共用同一套）：

1. 搜索结果回来先把英文列表整块铺上去，**不阻塞**等翻译。
2. 后台线程逐条补料，补到一个字段就发一个 Qt 信号回主线程，只重排那一行：
   - `translate.name_to_zh(标题)` → 第一行变成 `中文名（原英文名）`；
   - `thumbs.fetch_icon(图标地址, cache\icons, project_id, size=40)` → `item.setIcon(QIcon(本地png))`；
   - `translate.to_zh(简介)` → 第二行的简介换成中文。
3. 防串页：每次搜索 `self._gen += 1`，后台线程每条都对照 generation，用户换关键词或换分类后旧批次直接退出，不会把旧结果写进新列表。

几个细节：

- 原文本来就是中文、或译文和原文其实是同一个东西（去掉空格标点后相同），不再套括号，避免出现 `红石生电优化（红石生电优化）`；原标题自带括号时改用 `中文 ｜ 原文`，不叠成双层括号。
- 译文落盘在 `cache\translate.json`（启动时 `load_cache`，关窗口 `closeEvent` 里 `save_cache`），图标落盘在 `cache\icons\`。**第二次搜同样的词基本是秒出**：实测首次 30 条补料约 45 秒（公共翻译接口限速 0.25 秒/次），缓存命中后 1.2 秒全部到位。
- 部署包里已经带上跑过一次的 `cache`（227 个文件 / 6.85 MB），开箱就有常见模组的中文名和图标。

## 两个「装的东西不生效」的老 bug（已修）

这两个都出在 Qt 层，跟后端无关，但会让功能看起来"坏了"：

1. **装到哪 ≠ 启动读哪。** 下载页算目标目录的函数（`_dl_dir`）是"`versions\<版本id>` 存在就返回它"，而启动用 `_active_game_dir()`——整合包实例目录，或**确实开了**版本隔离的版本目录，否则是共享根目录。隔离开着时两者一致；隔离没开时，模组被装进 `versions\<id>\mods`，启动却读根目录，装了不生效；更糟的是这个动作会凭空建出 `mods` 目录，下一次启动的隔离探测就把它当"已隔离"，连带把共享存档切走。现在 `_dl_dir` 直接复用 `_active_game_dir()`，两处永远同一个答案。

2. **游戏版本解析错。** 列表里的 `mc` 以前取 `clientVersion or id`，而 Fabric / Forge / Quilt 的 id 是 `fabric-loader-0.20.1-1.20.1` 这种装载器 id，不是游戏版本。于是下载页的「游戏版本」输入框被填成一长串装载器 id，按版本筛选全失效（实测同一关键词：不筛版本搜出 4 条，筛了 1.20.1 只剩 1 条）。现在按 `clientVersion → inheritsFrom → id 里的 x.y.z` 三级解析，副标题也从 `Fabric · fabric-loader-0.20.1-1.20.1` 变成 `Fabric · 1.20.1`。

## 切主题后底下留一层旧界面（已修）

切深色时 `rebuild_ui()` 要把整窗拆掉重建（颜色都是模块级常量，老控件按旧色画过）。原来的拆法只取 `item.widget()`：

```python
while old.count():
    item = old.takeAt(0)
    widget = item.widget()   # 对布局项（不是控件）返回 None
    if widget is not None: ...
```

而根 layout 里有一个 `body`（`QHBoxLayout`，装着左侧栏 + 整个 `QStackedWidget` + 六个页面）。`body` 是布局项，`item.widget()` 对它返回 `None`，于是这一整块被**跳过**——侧栏、页面 stack、六个页面全都还挂在窗口上按旧坐标继续画。新界面再建一套叠上去，玻璃面板又是半透明的，于是深色底下能看见浅色的侧栏、版本设置、启动按钮，看起来像"界面分层了"。

现在的做法（`_drop_layout()`）：

1. 递归拆 layout：碰到嵌套 layout 就递归进去，里面的控件一样 `hide()` + `setParent(None)` + `deleteLater()`；
2. 兜底：重建前用 `findChildren(QWidget, Qt.FindDirectChildrenOnly)` 记下所有直接挂在窗口上的控件，重建后凡是**父级还是窗口本身**的（说明没被新界面接管）一律清掉。

验证：重建前后直接子控件都是 4 个（`holder` / 标题栏 `GlassPanel` / 侧栏 `GlassPanel` / `QStackedWidget`），浅→深→浅→启动页来回切截图均无残影。

## 启动动画（PCL 那种）

点「启动游戏」后的过场，分三段，都在 `MainWindow` 里：

1. **按钮变「正在启动 XXX…」+ 转圈。** `LaunchButton`（`QPushButton` 子类）在 `paintEvent` 里叠画一段 110° 的圆弧，`QTimer` 每 40ms 加 30°，不用子控件，所以改尺寸、换主题都不用额外收拾。
2. **280ms 后窗口以中心为锚缩小到 94% 并淡出**（`QPropertyAnimation` 的两条：`windowOpacity` 1→0、`geometry` 原矩形→中心缩小矩形，420ms，`OutCubic`）。先留 280ms 是让人看清"正在启动"，不至于一点反馈都没有就被收走。
3. **动画结束收进任务栏**（`showMinimized()`）。PCL 也是启动完就不抢屏；这里同样不自动回来，用户点任务栏才出来。

回来与例外：

- 从任务栏点回来（`changeEvent` 里的 `WindowStateChange`）→ 透明度、位置尺寸、动画标记一起复位，不会留一个半透明的小窗。
- **启动失败会把窗口叫回来**：`_launch_worker` 结束发 `sig_launch_result(ok)`，失败就走 `restore_after_launch(show_window=True)`，并在状态栏留「启动失败」。失败常常几毫秒就报（版本不存在、Java 缺失），比 280ms 的定时器还早，所以另记一个 `_launch_failed`，到点时不再淡出。
- 设置 → 启动器行为里的「启动动画」可以关：关掉就只 `showMinimized()`，不淡出、不缩小。
- 收尾时先把两条动画 `stop()` 再最小化，否则 `finished` 只来一次、另一条还会在最小化后继续把透明度推到 0（踩过这个，表现为"从任务栏恢复时先闪一帧全透明"）。

实测（源码版）：动画中段 `opacity=0.79`、`geometry` 1180×800 → 1144×775 且居中；结束 `isMinimized=True`、`opacity` 已复位 1.00；`showNormal` 后几何精确回到 1180×800；关掉开关时即时最小化且透明度保持 1.00；用不存在的版本触发失败，窗口 3 秒内回到原样、按钮复原「▶ 启动 · 测试失败版本」。

## 启动游戏默认简体中文（PCL 同款）

**做法**：启动命令里加 `--language <代码>`，这是 MC 1.11 起的官方启动参数，PCL 的「游戏语言」也是这么实现的。
位置在 `mainClass` 之后（`--server` 之前），见 `minelight\launch.py::build_command` 末尾。

**设置在哪**：设置 → 游戏设置 → 「游戏语言」，下拉四项：

| 选项 | 传的参数 | 说明 |
| --- | --- | --- |
| 简体中文（默认） | `--language zh_cn` | 装完直接进中文界面，不用先去 Options 翻语言再重开 |
| 繁体中文 | `--language zh_tw` | |
| English | `--language en_us` | |
| 跟随游戏内设置 | 不传 | 用 `options.txt` 里上次选的，启动器不插手 |

配置键是 **`game_language`**（不是老的 `language`——那是 Tk 版的启动器界面语言 zh/en，Qt 版没用到它，别混）。

**两个坑都做了保护**：

1. **1.8~1.10 不能传**：那几版客户端用 joptsimple 解析参数，遇到不认识的选项直接抛
   `UnrecognizedOptionException` 崩溃。所以先过 `launch._supports_language_arg()`：
   从 `root_id` / `version["id"]` / `jar` 里抓 `^(\d+)\.(\d+)`，`1.x` 且 `x < 11` 就不加；
   抓不出数字（自定义命名的版本）按现代版本处理。
2. **不跟用户自己写的参数打架**：附加游戏参数里已经有 `--language` 时不再追加一条。

**实测**（真机 `D:\V1.5\.minecraft`，26.4.1 的版本 JSON 真解析，库全在）：

- 26.4.1 生成的命令尾部：`… --versionType release --language zh_cn`（第 39 个参数），只出现一次。
- `game_language` 设成空 → 命令里没有 `--language`。
- 附加参数自己写 `--language en_us` → 只有一条 `--language en_us`（用用户的，不重复）。
- 版本号判断：`1.8.9` / `1.10.2` → 不加；`1.11` / `1.12.2` / `1.20.1-forge-47.4.32` / `26.4.1` / 空 / `mypack` → 加。
- 设置页下拉：默认显示「简体中文」；选「跟随游戏内设置」写 `""`，选「繁体中文」写 `zh_tw`。
- 顺带确认过：这台机器的 `options.txt` 本来就是 `lang:zh_cn`，所以现在这个版本看不出差别；
  新装的版本/整合包（第一次进是英文的那种）才会体现出来。

**3.1.7 补的一条**：`--language` 并不是所有版本都认。1.20.5 之后的 NeoForge 走
`net.neoforged.fml.startup.Client` 入口，实测日志里直接是
`Completely ignored arguments: [--language, zh_cn]` —— 参数被丢掉了，光靠命令行定不了语言。
所以 `build_command` 现在会先把 `<游戏目录>\options.txt` 里的 `lang:` 一行钉成目标语言
（`launch.ensure_language_option()`，只改这一行、别的设置原样保留，文件不存在就只写这一行），
再按老规矩给认得 `--language` 的版本补上命令行参数——两条路一起走，进游戏必是中文。

## 快捷启动（3.1.7，桌面快捷方式直接进游戏）

PCL 那种「双击图标直接进游戏，不用先开启动器」的做法，这版也有：

```
MineLightQt.exe --quick                # 用最近在玩的版本
MineLightQt.exe --quick 咒术回战        # 指定版本（版本名或 versions 下的目录名）
MineLightQt.exe --quick=神秘复苏整合包   # 另一种写法
```

- 认参数的函数是 `qt\main.py::_quick_argument(argv)`：只认 `--quick` / `-q` / `--quick=`，
  后面紧跟的是别的开关（`--foo`）就当没指定版本，不会把开关名当版本名吞掉。
- 选中 + 启动在 `MainWindow.quick_launch(selector)`：版本名 / key / launch 三种写法都能匹配，
  先精确后包含；不给名字时挑列表里第一个 `_last > 0` 的（列表已按 收藏 → 最近 排序），
  再退到第一行。
- 起来之后 `showMinimized()`，窗口在任务栏里；**起不来**（版本被删、缺 Java、缺 jar）时
  原有的 `_on_launch_result` 会把窗口恢复出来，不会留个看不见的进程。
- 桌面快捷方式「MineLight 快捷启动」就是这么配的（目标是 `MineLightQt.exe --quick`），
  想固定某个版本就在快捷方式的「目标」后面补版本名。

离屏验证（`QT_QPA_PLATFORM=offscreen` + 临时 config）：7 条参数解析用例全对；
假版本目录里点快捷启动 → 选中正确、日志写 `启动失败：缺少客户端 jar…`、窗口被叫回来（visible=True）。

## 启动速度（3.1.7 实测）

先说清楚一件事：**点「启动游戏」到能看见标题画面，绝大部分时间不在启动器这边。**
在真机（i5 + HD 4600 + SSD，`D:\V1.5\.minecraft`）上用 `%TEMP%\ab_launch.py` 量了一条完整链路：

| 阶段 | 耗时 | 谁在干活 |
| --- | --- | --- |
| 启动器准备（找 Java、核库、解 natives、拼命令行） | 3.1.1 是 **1280 ms**，3.1.7 是 **96 ms** | 启动器 |
| JVM 起来（`JVM Uptime at startup`） | ~1.3 s | java.exe |
| NeoForge 找模组 / Mixin 改类 / 注册内容（到 `Setting user`） | ~46 s | 模组加载器 |
| 资源包与图集合并（`Reloading ResourceManager` → `Sound engine started`） | ~30 s | 游戏本体 |
| 合计到标题画面 | **92.5 s** | |

所以这一版只动了第一行，也就是唯一归启动器的部分，四刀：

1. **`find_java()` 不再 `os.walk` 整个 JRE**（`minelight\mojang.py`）。Mojang 运行时是
   `runtime\<组件>\<平台>\bin\java.exe` 的固定三层结构，直接拼路径判断即可；布局对不上
   （老版本、手工塞的 JRE）才退回遍历。真机实测 **606 ms → 3~6 ms**。
2. **`os_arch()` 不再每次问 `platform.machine()`**。Windows 上第一次调用要走 130 ms 的
   sysinfo，结果又永远不变；改成先读 `PROCESSOR_ARCHITECTURE` / `PROCESSOR_ARCHITEW6432`
   （几乎零开销），读不到才回落 `platform`。同时把 `java.exe` 的查找结果按
   （runtime 目录, 组件）缓存在进程内，目录被删/挪走时靠 `os.path.exists` 自动失效。
3. **libraries 少走两趟**（`launch.build_command`）。原来为了 natives 清单和 classpath 把
   140 个库扫了三遍，现在一遍同时产出两样。
4. **库存在性检查一次 `os.stat`**（`launch.ensure_libraries`）。原来是 `exists()` + `getsize()`
   两次系统调用，141 个库就是 282 次。

合计：咒术回战 **1280 → 96 ms**，神秘复苏整合包 **900 → 87 ms**（同一脚本连测，含 Python
起进程的开销）。这 1 秒多省下来以后，启动器这边基本就是「点完立刻出 java 进程」。

**试过但不做的**：G1 那套调优参数（`-XX:+UseG1GC -XX:G1NewSizePercent=20 …`）。
在真机上 A/B 量过，加完是 96.2 s、不加是 92.5 s，在噪声里，**没有加快启动**，
所以没做成默认；想自己调的话「设置 → Java 参数」里写进去就行。
CDS（`-XX:ArchiveClassesAtExit`）也用不了：Mojang 自带的运行时没有 base CDS 档案，
JVM 直接报 `unsupported when base CDS archive is not loaded`。

**剩下的 90 秒想再快，只能动内容和系统**：两个大材质包（TZP、Excalibur）是 `Reloading
ResourceManager` 那 30 秒的主力，去掉一个就能省一截；再就是把 `.minecraft` 加进 360 的
白名单——110 多个 mod jar 每次启动都要被实时扫描一遍。

## 启动后冒出的黑色控制台窗口（已修）

**现象**：点启动之后，游戏照常起来，但屏幕上多一个白标题栏的黑框，标题就是
`D:\V1.5\.minecraft\runtime\java-runtime-epsilon\windows-x64\bin\java.exe`，里面滚着
`<log4j:Event ...>` 这种 XML 原文。

**成因**：`qt\main.py::_launch_worker` 原来是

```python
proc = subprocess.Popen(command, cwd=...)
```

`MineLightQt.exe` 是 `--windowed` 打包的 GUI 程序，自己没有控制台；而 `command[0]` 是
`java.exe`（控制台子系统程序）。Windows 的规则是：**父进程没有控制台时，给控制台子进程
新建一个**——于是每个游戏都附赠一个 conhost 窗口。这个窗口就是游戏的控制台（stdout），
所以里面全是 log4j 的 XML 版日志（游戏自己的 `logs\latest.log` 是纯文本，不受影响）。

**修法**：改走项目里本来就有的托管入口 `minelight\launch.py::GameProcess`：

- 它在 `os.name == "nt"` 下给 `Popen` 传 `creationflags=CREATE_NO_WINDOW` → 不分配控制台，
  黑框消失；同时把 stdout 收进管道（不丢日志）。
- 顺带接上两件原本缺的东西：`GameProcess` 的 `log_file` 尾随 `logs\latest.log`，
  游戏日志终于能进启动器日志区（XML 行在 `on_line` 里被过滤掉，只显示可读的那份，
  良性堆栈仍由 `GameLogFilter` 折叠）；`on_exit` 走新信号 `sig_game_exit`，
  退出后日志区写「游戏已正常退出 / 异常退出（代码 X）」，状态栏不再永远挂着「游戏运行中」。
- 启动页快捷操作里的「结束游戏」也就地接上了 `stop_game()`（调 `GameProcess.stop()`，
  terminate → 8 秒后 kill），不再是「还没搬到 Qt 版」。

**对照实测**（同一个 `java.exe`、同样接管道，只差 `creationflags`，父进程无控制台）：

| 写法 | 新冒出的 conhost 窗口 | stdout 行数 | 退出码 |
| --- | --- | --- | --- |
| `Popen` + PIPE，无 flags（旧写法） | **1 个**，标题 `...\bin\java.exe`（与截图一致） | 1055 | 0 |
| `Popen` + PIPE + `CREATE_NO_WINDOW`（新写法） | **0 个** | 1055 | 0 |

另用 `cmd /c timeout 3` 做过同类对照：裸 `Popen` 冒出 `ConsoleWindowClass`（标题 `C:\Windows\SYSTEM32\cmd.exe`），`CREATE_NO_WINDOW` 为 0。源码版 `_launch_worker` 端到端跑一遍：状态依次「解析 Java 运行时… → 游戏运行中 → 游戏已退出」，日志区「游戏已启动（PID …）」+「游戏已正常退出。」，进度条回 0，全程无新窗口。

## 启动页「删除版本」（已接上）

**现象**：点快捷操作里的红色「删除版本」，日志只出一句「「删除版本」还没搬到 Qt 版」，什么都不弹。

**成因**：不是权限问题，是**根本没接线**。`_build_quick_card` 里六个按钮是当年迁界面时铺的占位，点击统一走
`log("「%s」还没搬到 Qt 版")`；上一轮只把「结束游戏」接到了 `stop_game()`，「删除版本」还留在占位分支里。

**现在的 `MainWindow.delete_version()`**（`_ask_delete` 负责问话）：

1. 前置检查，任一命中就只提示、不动手：没选中版本 / 正在启动（`_launching`）/ 游戏还在跑（`_game.is_running()`）/ 有下载或安装正在跑（`_dl_installing`）。
2. **PCL 的实例不删**：`versions\<id>\PCL` 存在就弹「这是 PCL 的实例」，说明目录和存档归 PCL 管，请回 PCL 删（那边删会把这边卡片留成空壳，反过来也一样）。这台机器上「咒术回战」「神秘复苏整合包」都属于这类。
3. 整合包实例（`key` 以 `@` 开头，住在 `minelight\instances\<slug>`）走 `instances.remove()`，连它自己的 mods / 配置 / 存档整个目录删掉。
4. 普通版本走 `mojang.remove_version()`，删 `versions\<id>` 整目录——因为版本隔离时这个版本的 mods、saves、options、日志都在里面，所以**删版本必然连带它自己的存档和模组**，别的版本和整合包不受影响。
5. 确认框写清事实：路径、占用大小（`_size_text`：KB / MB / GB 自适应）、要删的 jar 数、存档世界数；`mojang.dependents()` 发现别的版本 `inheritsFrom` 它时，额外列出「删完会启动不了，需要重装」的版本名。
6. 按钮是「删除 / 取消」，**默认焦点停在取消**，回车不会误删；顺带在 `main()` 里装了 `qtbase_zh_CN` 翻译，剩下那些 info/警告框的 OK 也变成「确定」。
7. 删完在主线程收尾（`sig_delete_done`）：状态栏「已删除 X」、进度回 1、`refresh_versions()` 重扫；若删的正是当前选中的版本，则清掉 `version_id`、该版本的 `version_settings` / `play_stats` / `favorites` 条目并落盘，不留指向已删目录的脏数据。

**实测**（临时 `.minecraft` 里造版本，一个字节都没碰 `D:\V1.5\.minecraft`）：

| 用例 | 结果 |
| --- | --- |
| 普通版本（2 个 jar + 1 个存档世界，154 KB） | 弹框列出「mods（2 个 jar）、存档（1 个世界）」→ 删除后整目录消失，日志「已删除 TestVanilla，释放 154 KB」，列表里不再有它，`version_id`/统计/收藏/版本设置一并清掉 |
| PCL 实例 | 只弹「这是 PCL 的实例」，不弹确认框，目录原样保留 |
| 父版本被 `ChildV` 继承 | 确认框末尾列出「ChildV」，点取消后目录保留 |
| 整合包实例 | 弹「删除整合包」，确认后整包目录消失，列表 `@slug` 行消失 |
| 游戏运行中 / 正在启动 / 没选中 | 分别提示「先点结束游戏再删」「等它起来或者失败再删」「先在左边选一个要删的版本」 |
| 真机只读预演（全点一遍，全部答否） | 26.4.1 → 可删，93 MB；「咒术回战」「神秘复苏整合包」→ PCL 提示；三个版本目录 97.6 / 243.8 / 458.0 MB 前后不变 |
| 打包后 exe 实点 | 点红色「删除版本」→ 真弹确认框（26.4.1，93 MB，删除/取消），点取消后无任何删除 |

## 下载源与镜像

`minelight\net.py` 管所有 HTTP 下载，规则：

1. **`source=auto`**：先测速（`benchmark_sources()`，各拉 1.5MB、最多 4 秒），差别超过 15% 就选快的那个，10 分钟内复用结果。
2. **镜像 = `bmclapi2.bangbang93.com`**：探测不通就进 600 秒冷却，冷却期间不再尝试、也不计入测速耗时（否则每个文件先白等一次 40 秒超时）。`net.mirror_available()` 对外暴露当前状态，`forge.py` 装 NeoForge 时会用它决定要不要把安装器里的地址改成镜像。
3. 单 host 连续失败会 `_mark_host_dead`，避免死源拖慢整批文件。

实测这台机器上：官方源 0.38 MB/s，镜像全时段连不上（DNS 解析得到、TCP 连不上，属线路问题，不是代码问题）。

## 下载提速（2026-12-28 晚，实测调参）

拿 1.20.1 的 3600 个真实资源文件当样本，跑了两轮并发对比（`%TEMP%\bench_dl*.py`，可重跑）：

| 并发 | 吞吐 | 备注 |
| --- | --- | --- |
| 8 | 0.61 MB/s | 原来的库文件档位 |
| 16 | 0.88–1.16 MB/s | 原来的资源文件档位 |
| 24 | 0.91–1.07 MB/s | |
| **32** | **0.90–1.45 MB/s** | 甜点，取这个 |
| 48 | 0.09 MB/s | 有个文件读超时把整轮拖死 |
| 64 | 0.67 MB/s | 同上，还会直接把批次跑挂 |

改动：

- **资源文件 16 → 32 路**、**库文件 8 → 16 路**（装版本与启动前补库都改了）、**Java 运行时 8 → 12 路**、**整合包文件 8 → 16 路**。
- **失败补下**：以前 3600 个文件里坏 1 个就整包失败（报「有 1 个文件失败」）。现在第一轮跑完把失败的单拎出来，用 4 路低并发再下一遍，仍然失败才报错。单轮里失败超过 12 个（八成是断网）才提前中止。
- **不再串台**：读版本清单和装版本同时跑时，完成回调以前共用一个槽位，装完 1.20.1 后日志里会冒出「安装完成：<936 个版本的列表>」。改成每个后台任务带令牌分发回调。

端到端实测（同一台机器、同一个网络）：

| 场景 | 改前 | 改后 |
| --- | --- | --- |
| 从零装 1.20.1（22MB 客户端 + 64 库 + 3600 资源 / 624MB） | 231.3s | **140.9s（快 39%）** |
| GUI 下载页点「开始安装」装 1.20.1 | — | 96.5s |
| 重复装同一版本（全部命中已有文件） | — | 8.4s |
| 一个坏地址混在 12 个好文件里 | 整批失败 | 12 个好文件全到位，坏的那个重试一轮后如实报错 |

**试过但不采用的**：大文件 HTTP Range 分块下载（client.jar 21.9MB 分 8 块能到 5.1 MB/s，但同一条 CDN 时快时慢，4 块那次 0.89 MB/s 还读超时）。波动太大，宁可单连接稳着下。

## 实机验证记录（2026-12-28，Intel HD 4600 / OpenGL 3.2）

| 项目 | 耗时 | 结果 |
| --- | --- | --- |
| 原版 1.20.1 | 157s / 709.3MB | 3600 个资源、64 个库，启动到渲染 |
| Java 运行时 | 13s / 88.2MB | 403 文件（修镜像判死 bug 前要 20 分钟） |
| Fabric | 后端 3s / UI 8s | `fabric-loader-0.20.1-1.20.1`，启动到纹理图集 |
| Forge | 81s | `1.20.1-forge-47.4.32`，117 库，启动到声音引擎 |
| Quilt | 8s | `quilt-loader-0.31.0-beta.9-1.20.1`，99 库，启动正常 |
| 整合包（Fabulously Optimized 5.4.1） | 后端 10s / UI 84s | 51 文件 27.9MB，48 个 mod，0 missing，启动到 ImmediateFast/Sodium 初始化 |
| 模组（Clumps，fabric 1.20.1） | 搜索 1.2s / 装 2.0s | 自动带上前置 fabric-api；启动日志 `Loading 63 mods` 里出现 `- clumps 12.0.0.4` |
| 模组列表补中文名/图标（30 条） | 首次 45s / 缓存后 1.2s | 30 条里 28 条中文名、29 条中文简介、30 个图标全部到位 |
| 整合包列表补中文名/图标（30 条） | 首次 49s / 缓存后同上 | `精彩优化（Fabulously Optimized）`、`天空岛增强版（Hypixel） ｜ SkyBlock Enhanced (Hypixel)` |
| 切主题（浅→深→浅） | 每次 1.6s 内重建完 | 重建后直接子控件稳定 4 个，四张截图均无旧界面残影 |
| 启动动画 | 280ms 后开跑，420ms 收尾 | 中段 opacity 0.79 / 几何 1180×800→1144×775；结束收进任务栏且透明度复位 |
| 启动时的黑色控制台窗口 | — | 旧写法 1 个 conhost 黑框 / 新写法 0 个；`java.exe` 的 1055 行 stdout 照收，退出后状态「游戏已退出」 |
| 启动语言（`--language`） | — | 26.4.1 命令带 `--language zh_cn`（第 39 个参数）；1.8.9/1.10.2 自动跳过；用户自带 `--language` 不重复 |
| 删除版本 | 删除 154KB 测试版本 <1s | 连 mods/存档一起删、PCL 实例拒绝、子版本有提示；exe 实点弹「删除/取消」确认框，取消后无删除 |
| 全量冒烟（本轮） | 只读 108 步 / 写 30 步 / 联网 59s | 三套脚本 0 异常；Fabric 真装 231s 通过；六页浅深截图 12 张无遮挡 |

启动验证方式是 `launch.GameProcess` 拉起真实客户端并读日志，看到 `Setting user` / `Backend library: LWJGL 3.3.1` / `Reloading ResourceManager` / `Sound engine started` 即算过。离线账号日志里的 `Failed to verify authentication 401` 是正常提示。

## 已知限制

- **NeoForge 装不了**：`maven.neoforged.net` 的 DNS 能解析到 Cloudflare 段（108.162.163.116 等），但 443 的 TCP 直接超时；BMCLAPI 的 `/maven` 也超时、`github.com` 超时。代码会给出中文提示（去设置里填 HTTP 代理，或换条网络），不会抛一坨栈。本机目前没有任何代理在跑（系统代理关闭、无 7890/1080/10809 监听），所以这条暂时无法验通。
- 图标已经嵌进 exe 了（`assets\mine_light.ico`，16/32/48/64/128/256 六个尺寸；打包改走 spec 后写在它的 `_ICON` 里，安装包的 `SetupIconFile` 也指向它）；想换图标改这一个文件重打包即可。
- **没有代码签名、不自动装更新**：首次运行 SmartScreen 会提示「未知发布者」，点「更多信息 → 仍要运行」。3.1.0 起有更新**检查**（关于页 + 启动时静默一次），发现新版只提示并打开下载页，替换文件仍要用户自己来。
- **砍了 `opengl32sw.dll`**：显卡驱动完全不提供 OpenGL 的老机器会起不来，详见上面「体积瘦身」。
- 界面缩放（125%/150%）需要重启启动器才生效，壁纸和主题是即时的。

## 玻璃调参

设置 → 外观：**压缩**控制模糊半径（越大越糊），**虚化**控制壁纸本身的模糊倍率（默认是玻璃的 3 倍）。面板底色是「背后壁纸区域的平均色 + 固定 alpha」，所以换壁纸后会重新取样，不需要重启。

## 调试环境变量

- `MINELIGHT_CONFIG`：指定 config.json 路径（测试用，互不污染）
- `MINELIGHT_PAGE`：启动直接进某页（`launch`/`versions`/`download`/`online`/`settings`/`about`）

## 重新打包

一条命令：

```powershell
cd C:\Users\Administrator\Doubao\chats\2026-11-01\new-chat\MineLight
.\release.ps1              # onedir + onefile + 便携 zip + 安装包 + 体积/哈希清单 + latest.json
.\release.ps1 -SkipSetup   # 没装 Inno Setup 时只打两个 exe
.\release.ps1 -UpdateUrl 'https://…/MineLight-Setup-3.1.8.exe'   # 顺手把更新源地址写进 latest.json
.\release.ps1 -ManifestOnly -UpdateUrl 'https://…'               # 只重写 latest.json，不打包
```

它做四件事：先校验 `qt\main.py` 的 `APP_VERSION`、`qt\version_info.txt` 的 `filevers`、
`installer.iss` 的 `MyAppVersion` 三者一致（不一致直接抛错停下）；再清 `build_*` / `dist_*`；
然后按 `ML_ONEFILE` 把同一份 spec 打两遍；最后编安装包、打印三个产物的体积与 SHA256。

想单独打某一步，等价的手敲命令：

**1. 绿色目录版（onedir，安装包拿它当负载）**

```powershell
$py = "C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\python.exe"
$src = "C:\Users\Administrator\Doubao\chats\2026-11-01\new-chat\MineLight"
Set-Location $src
$env:ML_ONEFILE = '0'
& $py -m PyInstaller --noconfirm --distpath "$src\dist_qt" --workpath "$src\build_qt" "$src\MineLightQt.spec"
```

约 210 s，产物 69.4 MB / 65 个文件，exe 3.31 MB。图标、版本信息、要砍的组件都写在 spec 里，命令行不用再传参数。

**2. 单文件版（onefile）**

```powershell
$env:ML_ONEFILE = '1'
& $py -m PyInstaller --noconfirm --distpath "$src\dist_portable" --workpath "$src\build_portable" "$src\MineLightQt.spec"
```

约 238 s，产物 28.1 MB。打完把 `MineLightQt.exe` 改名成 `MineLight-<版本>.exe`（`release.ps1` 会自动改）。

**3. 安装包（Inno Setup 6）**

```powershell
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" "$src\installer.iss"
```

约 67 s，产物 21.8 MB。`installer.iss` 的负载目录是 `dist_qt\MineLightQt`，所以得先打 onedir。
中文语言包是 `qt\ChineseSimplified.isl`——Inno Setup 6.7.4 自带的语言列表里没有中文。

静默安装 / 卸载测试：

```powershell
Start-Process $setup -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/MERGETASKS=!desktopicon' -Wait
Start-Process "$env:LOCALAPPDATA\Programs\MineLight\unins000.exe" -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' -Wait
```

**改版本号要动三个地方**：`qt\main.py` 的 `APP_VERSION`、`qt\version_info.txt` 的
`filevers` / `prodvers` / `FileVersion` / `ProductVersion`、`installer.iss` 的 `MyAppVersion`。
三处不一致时，界面显示的号、资源管理器里的文件属性、安装包版本会互相打架——`release.ps1` 会拦住。

**部署到绿色目录（`MineLight-Qt\MineLightQt`）时注意三件事：**

1. 先关进程。文件被占用时 robocopy 会留一半新一半旧，还报一堆重试。
2. `/MIR` 会**删掉**目标目录里源里没有的文件——`config.json`、`main.py`、`README-Qt.md`
   都要在同步后补回（这次就把这份 README 删过一次）。
3. `/MIR` 之后必须再拷一次源码的 `qt\main.py`：打包产物里的 `main.py` 是打包那一刻的副本。

**两个坑：**

1. `powershell -File build_qt.ps1` 会因脚本是 UTF-8 无 BOM 被当 ANSI 读而报语法错，用 pwsh 7 的 `& .\build_qt.ps1`。
2. `build_qt.ps1` 是老的单命令版本，没有 spec 的过滤规则——要体积就去跑 `release.ps1`，
   别用 `build_qt.ps1` 打出来的包（那还是 107 MB）。

