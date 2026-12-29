## MineLight 3.1.3

桌面快捷方式双击直接进游戏——不用先开启动器再点「启动」。

### 新增：快捷启动（PCL 同款）

- `--quick` / `-q` / `--quick=版本名` 三种写法；不带版本名就用最近在玩的那个
- 启动后启动器窗口自己收进任务栏；起不来（版本被删、缺 Java、缺 jar）会把窗口弹回来，不会留个看不见的进程
- 桌面新增「MineLight 快捷启动」快捷方式，想固定某个版本就在「目标」后面补版本名

### 下载

| 形态 | 文件 | 适合 |
| --- | --- | --- |
| 安装版 | `MineLight-Setup-3.1.3.exe` | 日常用，带开始菜单、桌面图标、卸载器 |
| 单文件版 | `MineLight-3.1.3.exe` | 拷 U 盘 / 扔桌面就能跑 |
| 便携压缩包 | `MineLight-3.1.3-portable.zip` | 解压即用，解出来是 `MineLightQt\` 整个目录 |

### 校验（SHA256）

- `MineLight-Setup-3.1.3.exe` — `9B1A826904EF1C5689C52FA295D304730EBBFB7CA3E6CB31F6E54A6BB9221467`
- `MineLight-3.1.3.exe` — `31D9F9FDF54802976A53EB241D4EF16DE8442F2C407FEC8999FB13EF21D60F35`
- `MineLight-3.1.3-portable.zip` — `ADB8689FC9485DAFFAE114CBA199B6A29E93A4486B7A6127248C2E531F10DF6`

### 启动速度（3.1.2 起的优化，本版沿用）

启动器侧准备耗时：咒术回战 1280 ms → **96 ms**，神秘复苏整合包 900 ms → **87 ms**
（`find_java` 不再遍历整个 JRE、`os_arch` 结果缓存、libraries 三趟扫描合成一趟、`ensure_libraries` 用一次 `stat` 代替 `exists`+`getsize`）。

游戏本体到标题约 92 s，其中 NeoForge 找模组/注册 ~46 s、资源包与图集 ~30 s，不在启动器管辖内。

### 已知问题

- 远程更新默认读本仓库 Release 里的 `latest.json`（`releases/latest/download/latest.json`），也可以在「设置 → 更新」里换成自己的地址
- 安装版默认装到 `%LOCALAPPDATA%\Programs\MineLight`，别装到 Program Files（配置写不进去）
