## MineLight 3.1.7

上一版的自检只查「文件齐不齐」，这一版把**模组之间**也查了：缺前置、前置版本太旧、声明不兼容、模组是给别的 MC 版本编的——这些都会让游戏在加载模组阶段直接崩。

### 为什么加

整合包最常见的崩法不是缺文件，而是模组互相掐。日志里通常只有一句 `Missing or unsupported mandatory dependencies: mod x requires y`，看不出到底缺哪个前置、要求哪个版本。这一版直接把「谁要谁、要哪个版本、装的是什么」列出来。

### 查什么

- **前置模组缺没缺**：读 Fabric / Quilt 的 `fabric.mod.json`、NeoForge 的 `neoforge.mods.toml`、Forge 的 `mods.toml`、1.12 的 `mcmod.info`
- **依赖版本范围**：Maven 区间 `[1.20,1.21)`、比较符 `>=1.20 <1.21`、通配 `1.20.x`、`~` `^` `||` 都认；`0.5.11+mc1.20.1` 按 `0.5.11` 比
- **声明的不兼容**：Fabric 的 `breaks`、NeoForge 的 `type="incompatible"`
- **模组和本版本 MC 对不对得上**：`depends.minecraft` 和实例的 MC 版本比
- **模组要求的加载器版本**：`fabricloader` / `forge` / `neoforge` 和实例加载器版本比
- **同一个 modid 两份、jar 读不了**

两条「不算缺」的规则专门处理过，不然整包会刷满假警报：

- `provides` 别名——cloth-config 提供 cloth-config2、balm 提供 balm-fabric、fabric-api 提供 fabric
- 嵌套 jar——fabric-api 一个包里装着 53 个 API 子模块，NeoForge 有一堆只含 jarjar 的外壳包

### 结果长什么样

同一个「版本自检」对话框里多一行「模组依赖」，问题按级别分：

| 情况 | 级别 |
| --- | --- |
| 缺 required 前置、依赖版本不满足、声明不兼容、MC 版本对不上 | 挡启动（✗） |
| 加载器版本偏低 | 提示（!） |
| 可选建议（recommends / suggests）没装 | 只计数，不逐条刷 |

模组的问题不会自动修——启动器不改你的 `mods`；摘要里直接写「补前置 / 换对应 MC 版本的模组 / 去掉冲突的那个」。

### 实测

| 实例 | 模组 | 依赖条数 | 耗时 | 结果 |
| --- | --- | --- | --- | --- |
| 咒术回战（NeoForge 26.3） | 9 | 33 | 0.3 s | 全绿，另有 6 个可选建议没装 |
| 神秘复苏整合包（Fabric 1.20.1） | 75 | 269 | 1.1 s | 全绿，另有 14 个可选建议没装 |

顺带修了一个真实问题：有个模组的 `fabric.mod.json` 里带裸制表符，严格 JSON 读不了（游戏用的 Gson 能读），现在按宽松模式解析。

### 下载

| 形态 | 文件 | 适合 |
| --- | --- | --- |
| 安装版 | `MineLight-Setup-3.1.7.exe` | 日常用，带开始菜单、桌面图标、卸载器 |
| 单文件版 | `MineLight-3.1.7.exe` | 拷 U 盘 / 扔桌面就能跑 |
| 便携压缩包 | `MineLight-3.1.7-portable.zip` | 解压即用，解出来是 `MineLightQt\` 整个目录 |

### 校验（SHA256）

- `MineLight-Setup-3.1.7.exe` — `5B79AED86674D2605FC2EA0BE669F571423F0E6CC9D945C67787EDCB1B3C6BB8`
- `MineLight-3.1.7.exe` — `92136CB432D91428FD63F2D46CE5D1A0E9260F7F0F673894D7231F247D50F377`
- `MineLight-3.1.7-portable.zip` — `F380A03377209383AD26E75C84353ACD6FF94F1F8F1E5C5A2FB85E6E12B2FCE0`

### 回归

8 个测试脚本全绿：静态扫描 / 对抗输入 67 / 配置往返 34 / Zip Slip / 更新 32 / 版本自检 35 / **模组依赖 55（新增）** / 全功能巡检 156。

### 已知问题

- 依赖信息全靠模组自己声明；有的模组声明得糊（版本范围写成 `*`、或者根本懒得写前置），这种情况查不出来
- 只查「模组 ↔ 模组」「模组 ↔ MC / 加载器」，不查模组配置项冲突、不查数据包、不查光影包的兼容性
- 可选建议只计数不列名字，想看具体缺哪个可以把模组单独装一次看日志

