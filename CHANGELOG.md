# 更新日志

MineLight 是免费的 Minecraft 启动器，现在有两条线：

- **Qt 版（主线）**：`qt\main.py` + `minelight\` 后端，版本号 3.x。本日志记的是这条线。
- **Tk 版（维护线）**：`launcher.py`，版本号 2.1.1，能正常用，不再加新功能。

---

## 3.1.8 · 2026-12-31

全量体检版：把 Qt 版 5450 行界面 + 28 个后端模块、8 个回归脚本全过了一遍静态扫描与人工
读码，修掉 6 类真 bug，顺手把重复的文件工具函数收拢到一处。功能没有删减，界面没变化。

**修的 bug（按影响排序）**

- **版本独立设置从来没生效**（最重）：版本设置页存进 `version_settings` 的「内存 / Java /
  窗口尺寸 / 附加 JVM 参数」，启动时读的还是全局设置。现在合并规则抽成后端纯函数
  `launch.options_from(cfg, version_id)`：全局打底、版本覆盖，空值和 0 当「没填」回退，
  坏值退回默认；界面 `_launch_options()` 直接委托它，启动线程按合并结果拼命令行，Java 也是
  按合并结果挑（选了版本自带 Java 就用它，没有才去下）。
- **镜像自动测速在离线时反复重跑**：自动选源测速失败后不清状态，3600 个资源会各跑一次
  基准（镜像 2.5 s + 官方 6 s），能把下载拖成小时级。现在测速失败也进 180 秒冷却，冷却期内
  直接走默认顺序；换缓存、重置自动选源都会清掉冷却。
- **同一个 modid 有启用 + 禁用两份时，会丢掉启用的那份**：先到先得的逻辑按文件名排序，
  `.disabled` 那份排在前面就把启用的判成「重复」扔掉，于是依赖它的模组全被误报缺前置。
  现在以启用那份为准；两份都启用才算 error，一启一禁降为 warn 并在提示里说明游戏只加载
  启用的那个。
- **模组计数把禁用模组也数进去**：自检摘要的「模组 N 个」改成只数启用中的唯一模组，和
  问题列表口径一致。
- **Forge 的 `[[dependencies]]` 数组写法读不了**：老式 `mods.toml` 用数组形式声明依赖时
  解析会抛异常，整个模组的依赖检查被跳过。现在 dict 套 list、纯 list 两种都认。
- **natives 分类器硬编码成 64 位**：`launch.build_command` 里写死 `"64"`，32 位 Java 上会挑
  错 natives 目录。改成按当前 Java 架构判断。

**瘦身**

- 新增 `minelight\fsutil.py`：`dir_size` / `rmtree` / `read_lines` / `write_lines` 四个工具。
  `instances`、`mojang`、`worlds`、`packs`、`shaders` 里五份各自实现全删掉，统一走它
  （`rmtree` 是 onexc/onerror 双兼容 + 只读文件 chmod 重试，删版本、删库、删光影都吃这一份）。
- 隔离目录判定收到 `instances.active_dir()`：自检和「打开游戏目录」原来各写一套，容易漂移，
  现在同一个函数。
- 清掉死代码：`wallpaper.pillow_ready`、`LogTailer` 里重复的 `import time`、
  `net._atomic_replace` 的空赋值、`qt\main.py` 三处没用到的局部变量和多余 import。

**验证**

- pyflakes 全量扫描 + 自写 AST 脚本扫「定义但无人引用 / 可变默认参数 / 裸 except 吞异常 /
  跨模块函数体重复」，只剩一处 `TYPE_CHECKING` 导入的误报。
- 8 个回归脚本全绿：静态扫描、对抗输入 67 条、配置往返 34 条、Zip Slip、远程更新 32 条、
  版本自检 35 条、**模组依赖 62 条**（新增 7 例：重复 modid 以启用为准、一启一禁算 warn、
  两份都禁用不挡启动、数组形式依赖、内嵌 jar）、**全功能巡检 163 项**（新增 7 条版本设置
  合并断言）。
- 真实目录复验：咒术回战（NeoForge 26.3，9 模组 / 33 依赖）0.32 s 全绿；神秘复苏
  （Fabric 1.20.1，75 模组 / 269 依赖）0.94 s 全绿。
- 真实启动「咒术回战」：控制台收到 85 行日志、`latest.log` 正常增长、命令行里
  `-Xmx6144M` / `-Dprobe=1` / `--language zh_cn` 都在（版本设置确实覆盖了全局）。

## 3.1.7 · 2026-12-31

接上一版的自检，同一处再加**模组依赖与整合包适配检查**（`minelight\modcheck.py`）。

3.1.6 只查「文件齐不齐」，查不出「文件都在但模组互相掐」：缺前置、前置版本太旧、两个模组
声明不兼容、模组是给别的 MC 版本编的——这些都会让游戏在加载模组阶段直接崩，而日志里的报错
往往只有一句 `Missing or unsupported mandatory dependencies`。

- 读四种模组元数据：Fabric / Quilt 的 `fabric.mod.json`、NeoForge 的
  `META-INF/neoforge.mods.toml`、Forge 的 `mods.toml`、1.12 的 `mcmod.info`；只读 jar 里的
  元数据，不启动 Java、不动文件。
- 六类判断：缺前置（required / optional / discouraged）、依赖版本范围不满足、声明的不兼容
  （Fabric `breaks`、NeoForge `type="incompatible"`）、模组编译的 MC 版本对不上本实例、
  模组要求的加载器版本更高、同一个 modid 装了两份 / jar 读不了。
- 版本范围两种写法都认：Maven 区间 `[1.20,1.21)`、比较符 `>=1.20 <1.21`、通配 `1.20.x`、
  `~` `^` `||`；`0.5.11+mc1.20.1` 这种带构建元数据的按 `0.5.11` 比。
- 认两种「不算缺」：`provides` 别名（cloth-config → cloth-config2、balm → balm-fabric、
  fabric-api → fabric）与嵌套 jar（fabric-api 包内 53 个 API 子模块、NeoForge 的 jarjar 外壳包）。
- 只读结果进同一个自检对话框，问题分级：缺 required 前置 / 版本不满足 / 不兼容 / MC 对不上
  是 `error`，加载器版本偏低是 `warn`；可选建议只计数，不刷屏。
- 模组问题不自动修（启动器不改用户的 mods），摘要里直接写明该怎么办；文件缺件仍可「修复缺失」。

真实整合包实测：咒术回战（NeoForge 26.3，9 模组 / 33 条依赖）0.3 秒全绿；神秘复苏整合包
（Fabric 1.20.1，75 模组 / 269 条依赖）1.1 秒全绿，顺带发现一个 `fabric.mod.json` 里带裸
制表符、严格 JSON 读不了的 jar（Gson 能读，改成宽松解析后正常）。

回归新增 `tests\modcheck_test.py` 55 例，8 个脚本全绿。

## 3.1.6 · 2026-12-31

一个功能：**游戏版本自检**，对标 PCL 的「检查游戏完整性」。

进游戏前最常见的失败是「下载到一半断了」「把 jar 删了」「整合包解压不全」，现象都是启动后
一路报错或者卡在加载画面。这一版把「启动这个版本到底要用到哪些文件」逐项点一遍。

- 新模块 `minelight\selfcheck.py`：`check()` 只读检查（不下载、不改文件），`repair()` 才动手，
  并输出人读摘要 `summary_lines()`。
- 检查七类：版本描述 json 能读能解析 → 客户端 jar → 依赖库（含 natives 分类器，按 rules 过滤）
  → 资源索引 → 资源文件（逐个数，5149 个 1.9 秒）→ log4j 配置 → Java 运行时；
  顺带报 mods 数量与版本类型（原版 / Forge / NeoForge / Fabric / Quilt…）。
- 问题分两级：`error` 会挡住启动（缺 jar、缺库、json 坏），`warn` 能开但会缺贴图音效
  （缺资源文件、缺日志配置、没装 Java）。
- 「修复缺失」复用启动器那套 `net.BatchDownloader`：测速选源、16 线程、断点续传、失败补下一轮。
- 入口：快捷操作卡片新增整宽按钮「版本自检（检查文件完整性）」；对话框里「打开游戏目录 /
  重新检查 / 修复缺失 / 关闭」，检查与修复都在后台线程，关掉对话框会中止下载。
- 设置里指定了 `java` 就按它算（和启动时一致），没填才去 `runtime\` 里翻。
- 版本目录里有 `mods` / `.minelight-isolated.json` 就按隔离目录算，模组数与存档目录才对得上。

回归新增 `tests\selfcheck_test.py` 35 例（手搭最小 .minecraft + 本地假源，不联网），
7 个脚本全绿。

## 3.1.5 · 2026-12-29

一个修复：**远程更新在国内网络下真的能用**。

3.1.3 的更新源只有 GitHub Release 的 `latest.json`。本机实测对 `github.com` 的 TLS 握手
大约一半会失败，`raw.githubusercontent.com` 直接不通，于是打包后的 exe 自动检查更新时
静默失败——没有日志、没有提示，看着就像这功能没做。

- 更新源变成有序列表 `UPDATE_DEFAULT_URLS`：jsDelivr CDN 在前、GitHub Release 在后；
  设置里自己填的地址仍排最前，并由 `update_candidates()` 去重。
- `check_update` 改在后台线程里逐个试，收集 `errors`；用「版本号更大者胜」挑结果，
  于是 CDN 缓存还停在旧版时，GitHub 上的新版也能被取到。
- 结果结构改成 `{"ok", "info", "errors"}`：`_on_update`、「关于」页 `_apply_update`、
  「设置 → 更新」页 `_on_upd_result` 三处同步；失败时把每个源各自的原因拼进日志与提示。
- 回归脚本把「单源行为」与「多源兜底」分开测，新增 4 例（退到默认源 / CDN 旧版取新版 /
  多源全失败不弹窗 / 全失败日志逐个列原因），共 32 例全过。

---

## 3.1.3 · 2026-12-29

一个功能：**快捷启动**。桌面快捷方式带上 `--quick`，双击就直接把游戏跑起来，
不用先开启动器再点「启动」；窗口自己收进任务栏，要操作再点回来。

- 新增 `MainWindow.quick_launch(selector)`：按版本名 / 目录名选中并启动；不给名字时用
  列表里第一个「真玩过的」版本（列表本来就按 收藏 → 最近在玩 排序）。
- 新增 `_quick_argument(argv)`：认 `--quick [版本名]`、`--quick=版本名`、`-q`；
  后面跟的是别的开关（`--foo`）就当没给版本，不会误吞。
- 入口接好：`--quick` 命中 → `showMinimized()`；起不来（版本被删、缺 Java）时
  `_on_launch_result` 照旧把窗口叫回来，不会留个看不见的进程。
- 桌面上新增「MineLight 快捷启动.lnk」，指向 `MineLightQt.exe --quick`。

---

## 3.1.2 · 2026-12-29

这一版只干一件事：把「点启动游戏」到「java 进程真正起来」这段启动器自己的耗时砍掉。
真机实测 1280 ms → 96 ms（咒术回战）/ 900 ms → 87 ms（神秘复苏整合包）。

- **`find_java()` 不再遍历整个 JRE**（`minelight\mojang.py`）：Mojang 运行时是
  `runtime\<组件>\<平台>\bin\java.exe` 固定布局，直接拼路径；布局不符才退回 `os.walk`。
  606 ms → 3~6 ms。
- **`os_arch()` 改读环境变量并缓存**：`platform.machine()` 第一次调用要 130 ms，结果不变，
  没必要每次问；拿不到再回落 `platform`。java 路径也按（runtime 目录, 组件）缓存在进程内，
  目录被挪走自动失效。
- **libraries 三趟扫描合成一趟**（`launch.build_command`）：natives 清单和 classpath 一起产出。
- **库存在性检查一次 `os.stat`**（`launch.ensure_libraries`）：原来是 `exists()` + `getsize()`。
- **`options.txt` 语言兜底**（`launch.ensure_language_option`）：1.20.5 之后的 NeoForge
  会把 `--language` 当未知参数丢掉（实测日志 `Completely ignored arguments: [--language, zh_cn]`），
  所以改成先钉 `options.txt` 的 `lang:` 行，再给认这个参数的版本补命令行参数。
  只动这一行，其余设置原样保留。

测过但**没做**的：G1 调优参数（真机 A/B：加 96.2 s、不加 92.5 s，在噪声里，没加快启动）、
CDS 类数据共享（Mojang 运行时没有 base CDS 档案，JVM 直接拒绝）。

游戏本体那 92 秒的构成（同一台机器实测）：JVM 1.3 s + 模组加载 46 s + 资源图集 30 s，
不在启动器能管的范围。想再快只能减材质包或给 `.minecraft` 加杀软白名单，README 里写了。

---

## 3.1.1 · 2026-12-29

这一版没有新功能，全是查出来的毛病。全量回归 10 个脚本、285 例，0 失败；
新增的 `tests\deep_patrol.py` 把 27 个后端模块的公开接口在真实游戏目录上跑了 156 项。

### 修：Java 版本判错（会让用户装错 Java）

`crash.needed_java()` 把 **1.20.5 及以上全判成 Java 17**，可 1.20.5 / 1.20.6 / 1.21 /
26.x 都编译到 Java 21。用户照着它去配 Java，启动就是 `UnsupportedClassVersionError`。

原因是取版本号时只留了前两段，`1.20.4` 和 `1.20.5` 拆不开。现在取三段并按
`>= 1.20.5 → 21 / >= 1.18 → 17 / >= 1.17 → 16` 分档，26.x 这种新版本号自动落到 21。

### 修：崩溃只报「异常退出」，不说为什么

Qt 版一直没有把 `minelight\crash.py` 接进界面 —— 游戏崩了只在日志里写一句
「游戏异常退出（代码 N）」，用户还得自己去翻 `crash-reports`。

现在异常退出后自动读一次崩溃报告（没有就看 `latest.log` 末尾），认出原因就往日志区贴：

```
游戏异常退出（代码 1），完整输出在 logs\latest.log。
从 崩溃报告 里看，最可能的原因是：内存不够（java.lang.OutOfMemoryError: Java heap space）
  · 内存不够：设置 → 性能里把最大内存调大（整合包一般 4–6 GB），或先少装几个模组。
```

读报告放在后台线程（报告可能几百 KB），认不出就什么也不说，不拿「暂未发现原因」占地方。

`crash.py` 同时补上了它文档里承诺、实际却缺的「怎么办」：12 条规则各配一句处置建议
（`ADVICE` / `advice()` / `suggestions()` / `_selfcheck()`），`_selfcheck()` 用来兜底
「规则加了但建议忘了写」。

### 修：换更新源后，关于页还写着「还没设更新源」

关于页那句提示只在页面构建时算一次，切页不重建，所以在设置里填完地址回来看还是旧文案。
给 `AboutPage` 加了 `refresh_on_show()`，切回这一页就重算。

### 修：设置页「立即检查」点了没反应

原来直接调 `win.check_update()`：没设更新源时只往日志区写一行（不看日志就等于没反应），
检查中按钮也不禁用，能连点。现在「立即检查」会自己更新旁边那行状态 ——
「还没设更新源 / 正在检查更新… / 检查失败：xxx / 有新版本 x.y.z / 已是最新版本」，
检查期间按钮禁用，结果回来恢复。关于页那边也补了「已经在查了就别再摁」的判断，
免得连点把按钮锁死。

### 修：静态扫描脚本自己制造假问题

`tests\audit_bug.py` 两条规则写得太宽，把好代码报成 bug，几十条噪音盖住了真问题：

- `x is None` 被报成「用 is 比较字面量」—— 对 `None`/`True`/`False`/`Ellipsis` 用 `is`
  才是正确写法，现在只对别的常量报。
- `Image.open()` / `webbrowser.open()` / `archive.open()` 被当成内置 `open()`，一律报
  「未指定 encoding」。现在只看裸 `open()`，并且认 `encoding=` 关键字和第 4 个位置参数。

改完这两条，171 条报告里的假问题全部消失，只剩「`except: pass` 静默吞异常」一类 ——
逐条看过，都是「尽力而为」的清理/探测逻辑，保留。

### 测试

- 新增 `tests\deep_patrol.py`：只读层在真实 `D:\V1.5\.minecraft` 上跑（实例、版本继承链、
  版本隔离下的模组扫描、存档、资源包、光影、服务器列表、崩溃归因、可更新模组）；
  读写层在临时目录里跑完整生命周期（实例增删改、资源包顺序与启停、光影切换、存档备份
  还原复制改名删除、服务器列表往返、模组装卸、启动命令组装、版本改名删除、整合包识别、
  壁纸渲染、本地 HTTP 下载 + SHA1 校验、失败不落盘）；纯函数层跑版本比较、崩溃归因、
  地址解析、规则过滤。已并入 `run_tests.ps1` 的 fast 组。
- `audit_bug.py` 修好两条误报规则。

---

## 3.1.0 · 2026-12-29

### 新增：远程更新

启动 3.5 秒后静默查一次更新源（24 小时内不重复），发现新版弹一个窗：当前版本 → 新版本、
发布时间、体积、SHA256 前 12 位、更新说明，三个按钮「跳过这个版本 / 稍后 / 前往下载」。
点「前往下载」用系统浏览器打开下载页。

**只检查，不自动下载、不替换文件。** 原因：正在运行的 exe 锁着自己，Windows 上没法原地
替换；要真做得先有代码签名，再写一套「下载到临时目录 → 退出前换名 → 下次启动完成替换」，
中途断电就是个半截安装，出错面比它省下的三次点击大得多。

- 关于页：版本号下面多一行状态（还没设更新源 / 已是最新 / 有新版本 x.y.z），按钮行加
  「检查更新」，检查中按钮禁用，结果回填到那行。
- 设置页新增「更新」分组：启动时自动检查的开关、更新源地址（`latest.json` 的 URL）、
  「立即检查」。换源会清掉 `last_check` 和跳过记录，下次启动立刻查。
- 更新源两种格式都认：自定义 `latest.json`，或 GitHub Releases API 的原始 JSON
  （`/releases/latest`，读 `tag_name` + `html_url`）。必填只有 version 和 url 两项，
  缺了就静默放弃，不弹一个点不动的窗。
- 版本号比较按段拆数字，`3.1.0-beta2` 当 `3.1.0` 处理，同版本、降级、乱码都不提示。
- `release.ps1` 发版时顺手生成 `dist_setup\latest.json`（version / date / url / size /
  sha256 / notes），把 url 里的 `OWNER/REPO` 改成自己的仓库，跟安装包一起传 Release 就能用。
- 更新源默认留空：没填就完全安静，不打扰。老 `config.json` 里没有 `update` 键也能正常起
  （键在 `minelight\config.py` 的 `DEFAULTS` 登记了，缺了自动补默认值）。

### 测试

- 新增 `tests\update_test.py` 28 例：版本号比较（含 `v` 前缀、`-beta` 后缀、四段版本）、
  manifest 解析（正常 / GitHub 风格 / 缺 url / 非 dict / size 乱值）、本地 HTTP 真拉取后
  的弹窗触发、同版本与降级不弹、坏 JSON 不崩、跳过版本、24 小时节流。已并入
  `run_tests.ps1` 的 fast 组。
  比对用的「新版本」按当前 `APP_VERSION` 主号 +1 现算，不写死数字 —— 否则下次升版本
  （3.1.0 → 3.2.0）这份测试会把自己当成「同版本」，四条弹窗用例一起变红。
- 修了 `tests\rt_test.py` 里 4 条签名写错的用例（`servers.remove` 收下标、
  `packs.set_enabled` 收 scan 出来的 dict、`instances.list_all` 的键叫 `slug`、
  `mods.install` 收文件列表且返回文件名），现在 34 例全过。fast 组共 128 例无失败。

---

## 3.0.0 · 2026-12-29

第一个有正式版本号、有安装包的版本。此前 Qt 版都是内测迭代，不单独记版本号。

### 三种形态

| 形态 | 产物 | 体积 |
| --- | --- | --- |
| 绿色目录版 | `dist_qt\MineLightQt\` | 69.3 MB / 63 个文件 |
| 单文件便携版 | `dist_portable\MineLight-3.0.0.exe` | 28.1 MB |
| 安装包 | `dist_setup\MineLight-Setup-3.0.0.exe` | 21.8 MB |

### 新增

- `release.ps1`：一条命令发版。先校验三处版本号一致（`qt\main.py`、`qt\version_info.txt`、
  `installer.iss`），再打两个包、编安装包、算 SHA256，最后打印清单。版本号没改齐会直接拦住。
- `MineLightQt.spec`：onedir 和 onefile 共用一份打包配置，用 `ML_ONEFILE` 环境变量切换，
  不再靠两条手敲的长命令，省得哪天漏参数。
- 中文安装向导。语言包 `qt\ChineseSimplified.isl` 随仓库走，不依赖 Inno Setup 自带
  （Inno Setup 6.7.4 自带的语言列表里没有中文）。
- exe 文件属性：版本 3.0.0、产品名「MineLight 启动器」、界面语言简体中文
  （`qt\version_info.txt`）。右键属性里能看到。
- 应用图标，六个尺寸（16/32/48/64/128/256），三个 exe 都嵌了同一个。
- 回归脚本入仓 `tests\`：8 个脚本 + `run_tests.ps1`，覆盖静态扫描、67 例对抗输入、
  25 项配置读写往返、Zip Slip、关窗拦截、六页 UI 遍历。

### 体积：绿色版 107.5 MB → 69.3 MB

砍掉 38.2 MB，都是确认用不上的：

| 砍掉的 | 体积 | 为什么能用不上 |
| --- | --- | --- |
| `PySide6\opengl32sw.dll` | 19.7 MB | Qt 拿不到硬件 OpenGL 时的软件渲染回退。2012 年后的显卡都有硬件 OpenGL |
| `PIL\_avif.*.pyd` | 7.5 MB | AVIF 解码器。壁纸和封面只用 jpg / png / webp |
| `PySide6\translations` 里 98 个语种 | 6.6 MB | 只留 `qtbase_zh_CN.qm`，界面只用中文标准按钮文案（确定/取消/浏览…） |
| `Qt6Network.dll` + `QtNetwork.pyd` | 2.7 MB | 代码里一次都没用过 QNetwork，联网全走后端 `urllib` |
| `qtiff.dll` | 1.0 MB | TIFF 图片插件。没人拿 TIFF 当壁纸或封面 |

单文件版 43.1 → 28.1 MB，安装包 30.3 → 21.8 MB。

### 性能

- **下载**：单线程改分段并发，同一个版本实测 231.3s → 140.9s。
- **启动**：实测 4.0s（绿色版，到首帧）。拆开是框架导入 1.16s、界面构建 1.55s、首帧 0.65s。
  壁纸那一段只占 0.16s —— 一开始怀疑它慢，实测后确认不是瓶颈，所以没做壁纸缓存
  （多一套缓存文件和失效逻辑，只省 3%）。
- **单文件版冷启动 5.5s**：多出来的时间是一次性解压到临时目录，PyInstaller 单文件的固有代价。

### 修复

- 装到 Program Files 会导致设置写不进去（`config.json` 就放在 exe 旁边，而那个目录普通用户只读）
  → 安装包默认装到 `%LOCALAPPDATA%\Programs\MineLight`，目录可写、不需要 UAC。
- 静默安装会覆盖用户已有的桌面快捷方式 → 文档给出 `/MERGETASKS=!desktopicon`。
- `tests\bug_smoke.py` 里 6 条用例是错的，已修：其中 4 条其实是安全校验正常拦下了，
  却被旧写法记成"失败"（新增 `case_raises`，断言必须抛异常才算通过）；另外 2 条调用的
  函数签名早就变了（`dropfiles.handler` 这个属性不存在、`save_from_zip` 少传 `cache_dir`）。

### 已知限制

- **没有代码签名**。首次运行 Windows SmartScreen 会提示「未知发布者」，
  点「更多信息 → 仍要运行」。个人开发者拿不到能过 SmartScreen 的证书，自签名无效。
- **没有自动下载安装**。3.1.0 起有更新检查（关于页手动查 + 启动时静默查一次），
  发现新版只提示和给链接，下载和替换仍由用户自己做 — 原因见 3.1.0 那节。
- **砍掉 `opengl32sw.dll` 的代价**：显卡驱动完全不提供 OpenGL 的老机器会起不来。
  真遇到就换回 2.x。
- Python + Qt 打包的固有体积和启动时间，比 PCL（C#，约 20 MB，1s 内起来）重。
