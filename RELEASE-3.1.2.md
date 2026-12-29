# MineLight 3.1.2 · 启动提速

这一版只有一个目标：把「点启动游戏」到「java 进程真正起来」这段**启动器自己**的耗时砍掉。
游戏本体那 90 秒不在这一版的范围里（原因见下，给了两条能真正再快的办法）。

## 下载

| 版本 | 文件 | 大小 |
| --- | --- | --- |
| 安装版（推荐给朋友） | `MineLight-Setup-3.1.2.exe` | 21.87 MB |
| 单文件绿色版 | `MineLight-3.1.2.exe` | 28.10 MB |
| 便携压缩包（onedir） | `MineLight-3.1.2-portable.zip` | 28.91 MB |

SHA256：

```
51A7697E1ED89233D614E2CE1B4D330123D978DFA1E06D6E8EF3228289050180  MineLight-Setup-3.1.2.exe
FCE7A83873D1BF62C582FF9629ABAFC456ED6ED757174AEF761F9D7ED89E8EE4  MineLight-3.1.2.exe
1DB28766FBA1F53D5BA63DCE8ABDA8E990D8612E21EE7DBC5B5E3580CA39BEA8  MineLight-3.1.2-portable.zip
```

## 启动器这边快了 10 倍以上（真机实测）

同一台机器（i5 + Intel HD 4600 + SSD，`D:\V1.5\.minecraft`），同一份脚本连测：

| 版本 | 咒术回战（NeoForge 26.3，9 个 mod） | 神秘复苏整合包（Fabric 1.20.1，75 个 mod） |
| --- | --- | --- |
| 3.1.1 | 1280 ms | 900 ms |
| 3.1.2 | **96 ms** | **87 ms** |

四项改动：

1. **`find_java()` 不再遍历整个 JRE** —— Mojang 运行时是 `runtime\<组件>\<平台>\bin\java.exe`
   的固定三层结构，直接拼路径；布局不符（老版本、手工塞的 JRE）才退回 `os.walk`。
   真机 606 ms → 3~6 ms。
2. **`os_arch()` 改读环境变量并缓存** —— `platform.machine()` 在 Windows 上第一次调用要走
   130 ms 的 sysinfo，结果又永远不变；现在先读 `PROCESSOR_ARCHITECTURE`，读不到才回落。
   同时把 java 路径按（runtime 目录, 组件）缓存在进程内，目录被挪走会自动失效。
3. **libraries 三趟扫描合成一趟** —— 原来为 natives 清单和 classpath 把 140 个库扫三遍。
4. **库存在性检查从两次系统调用改成一次** —— `exists()` + `getsize()` → 一次 `os.stat()`。

## 顺手补的一个真 bug

1.20.5 之后的 NeoForge 走 `net.neoforged.fml.startup.Client` 入口，会把 `--language` 当成
未知参数直接丢掉（真机日志：`Completely ignored arguments: [--language, zh_cn]`）。也就是说
**「启动游戏默认简体中文」在 NeoForge 26.x 上一直是失效的**。现在改成先把
`<游戏目录>\options.txt` 的 `lang:` 一行钉成目标语言（只改这一行，其他设置原样保留），
再给认得这个参数的版本补上命令行参数，两条路一起保证。

## 试过但不做的

- **G1 调优参数**（`-XX:+UseG1GC -XX:G1NewSizePercent=20 -XX:G1ReservePercent=20 …`）：
  真机 A/B 量过，加了 96.2 s、不加 92.5 s，在噪声里，**没有加快启动**，所以没做成默认。
  想自己调，「设置 → Java 参数」里写进去就行。
- **CDS 类数据共享**（`-XX:ArchiveClassesAtExit` / `-XX:+AutoCreateSharedArchive`）：
  Mojang 自带的运行时没有 base CDS 档案，JVM 直接报
  `unsupported when base CDS archive is not loaded`，用不了。

## 那 90 秒到底在干什么

同一次启动，日志时间戳拆出来的：

| 阶段 | 耗时 |
| --- | --- |
| JVM 起来（`JVM Uptime at startup`） | ~1.3 s |
| NeoForge 找模组 / Mixin 改类 / 注册内容（→ `Setting user`） | ~46 s |
| 资源包与图集合并（`Reloading ResourceManager` → `Sound engine started`） | ~30 s |

**想再快，只有这两条真管用**：

1. **少一个材质包**。`Reloading ResourceManager` 那 30 秒的主力是 TZP 和 Excalibur 两个
   大型材质包，去掉一个立刻见效。
2. **把 `.minecraft` 加进杀软白名单**。110 多个 mod jar 每次启动都要被实时扫描一遍，
   360 这类全套防护的机器上尤其明显。

## 系统要求

Windows 10/11 x64，4 GB 内存起（整合包建议 6 GB 物理内存 + 分配 4 GB）。
Java 运行时由启动器按版本自动下载，不用自己装。

## 已知问题

- `dist_setup\latest.json` 里的下载地址还是占位（`OWNER/REPO`），所以旧版的「检查更新」
  目前连不到真地址；等仓库定下来填上就生效。
- PCL 建的实例标着「PCL」，MineLight 里只读，删版本请回 PCL 删。
