<#
.SYNOPSIS
    MineLight 一键出包：onedir + onefile + 安装包，最后打印体积与 SHA256。

.DESCRIPTION
    做四件事，串成一条命令，省得每次手敲三段 PyInstaller/ISCC 命令：

      1. 从 qt\main.py 读出 APP_VERSION，校验 installer.iss 的 MyAppVersion
         和它一致（版本号写错是最容易出的事故，这里直接拦住）。
      2. 用 MineLightQt.spec 打 onedir（绿色目录版）和 onefile（单文件便携版）。
      3. 调 Inno Setup 编 dist_setup\MineLight-Setup-<版本>.exe。
      4. 算三个产物的 SHA256，打印一张清单表。

    先把 dist_*/build_* 清掉再打，避免上一轮的残留文件混进新包（spec 砍掉的
    opengl32sw.dll 之类正好是靠这一步彻底消失的）。

.PARAMETER Version
    只用来做校验提示，不会自己去改源码。真要换版本号，得同时改：
      qt\main.py 的 APP_VERSION      ← 界面和 exe 属性都读这个
      qt\version_info.txt 的 filevers/prodvers
      installer.iss 的 MyAppVersion
    三处都改了再跑本脚本，它才校验得通过。

.PARAMETER Python
    指定带 PyInstaller + PySide6 + Pillow 的 python.exe。不填就自动找。

.PARAMETER SkipSetup
    只打两个 exe，不编安装包（没装 Inno Setup 时用）。

.EXAMPLE
    .\release.ps1

.EXAMPLE
    .\release.ps1 -SkipSetup
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$Python = "",
    [switch]$SkipSetup,
    # 更新源的下载直链。不填就留 OWNER/REPO 占位，等你自己替换。
    [string]$UpdateUrl = "",
    # latest.json 的更新说明。不填就从 CHANGELOG.md 当前版本那段自动抓。
    [string]$Notes = "",
    # 只重建 dist_setup\latest.json，不重新打包（改更新源地址、改说明时用）。
    [switch]$ManifestOnly
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
Set-Location -LiteralPath $Root

function Write-Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Warn2($msg) { Write-Host "    ! $msg" -ForegroundColor Yellow }
function Write-Ok($msg) { Write-Host "    $msg" -ForegroundColor DarkGray }

# ---------------------------------------------------------------- 1. 找 Python
function Resolve-Python([string]$Explicit) {
    if ($Explicit) {
        if (-not (Test-Path -LiteralPath $Explicit)) { throw "指定的 python 不存在：$Explicit" }
        return $Explicit
    }
    $cands = @()
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $cands += $cmd.Source }
    $sandbox = Join-Path $env:LOCALAPPDATA 'Doubao\User Data\sandbox_runtime\bases'
    if (Test-Path -LiteralPath $sandbox) {
        Get-ChildItem -LiteralPath $sandbox -Directory -ErrorAction SilentlyContinue | ForEach-Object {
            $p = Join-Path $_.FullName 'python\python.exe'
            if (Test-Path -LiteralPath $p) { $cands += $p }
        }
    }
    foreach ($c in $cands) {
        & $c -c "import PyInstaller, PySide6, PIL" *> $null
        if ($LASTEXITCODE -eq 0) { return $c }
    }
    throw "找不到同时装了 PyInstaller / PySide6 / Pillow 的 Python，请用 -Python 指定路径。"
}

# ------------------------------------------------------------ 2. 版本号一致性
Write-Step '读版本号'
$mainPy = Join-Path $Root 'qt\main.py'
$m = Select-String -LiteralPath $mainPy -Pattern '^APP_VERSION\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $m) { throw "qt\main.py 里没找到 APP_VERSION 常量。" }
$appVer = $m.Matches.Groups[1].Value
Write-Ok "qt\main.py  APP_VERSION = $appVer"

$mIss = Select-String -LiteralPath (Join-Path $Root 'installer.iss') -Pattern '^#define MyAppVersion "([^"]+)"' | Select-Object -First 1
if (-not $mIss) { throw "installer.iss 里没找到 MyAppVersion。" }
$issVer = $mIss.Matches.Groups[1].Value
Write-Ok "installer.iss  MyAppVersion = $issVer"
if ($issVer -ne $appVer) {
    throw "版本号不一致：main.py 是 $appVer，installer.iss 是 $issVer。改齐了再发版。"
}

$mVil = Select-String -LiteralPath (Join-Path $Root 'qt\version_info.txt') -Pattern 'filevers=\(([\d,\s]+)\)' | Select-Object -First 1
$vilClean = if ($mVil) { $mVil.Matches.Groups[1].Value -replace '\s', '' } else { '' }
$expectClean = (($appVer -split '\.') + @('0', '0', '0'))[0..3] -join ','
if ($vilClean -ne $expectClean) {
    Write-Warn2 "qt\version_info.txt 的 filevers=($vilClean)，和 $appVer 对不上（应该是 ($expectClean)）"
    Write-Warn2 "exe 右键属性里的版本号会不准，但不影响运行。"
}

if ($Version -and $Version -ne $appVer) {
    Write-Warn2 "-Version $Version 和源码里的 $appVer 不一致，按源码的 $appVer 继续。"
}

# ------------------------------------------------- 2b. latest.json 的两个工具
function Get-ChangelogNotes {
    param([string]$Ver)
    $md = Join-Path $Root 'CHANGELOG.md'
    if (-not (Test-Path -LiteralPath $md)) { return "" }
    $lines = Get-Content -LiteralPath $md -Encoding UTF8
    $start = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match ('^##\s+' + [regex]::Escape($Ver) + '\b')) { $start = $i; break }
    }
    if ($start -lt 0) { return "" }
    $items = @()
    $current = $null
    for ($j = $start + 1; $j -lt $lines.Count; $j++) {
        $line = $lines[$j]
        if ($line -match '^##\s') { break }
        if ($line -match '^\s*###\s+(.+)$') {
            if ($current) { $items += $current; $current = $null }
            $items += ('【' + $Matches[1].Trim() + '】')
            continue
        }
        if ($line -match '^\s*-\s+(.+)$') {
            if ($current) { $items += $current }
            if ($items.Count -ge 6) { $current = $null; break }
            $current = $Matches[1].Trim()
            continue
        }
        # 列表项的续行（缩进对齐的普通段）接到上一项后面，别把句子截断
        if ($current -and $line.Trim() -and $line -notmatch '^\s*[#>|]') {
            $current += ' ' + $line.Trim()
        }
    }
    if ($current) { $items += $current }
    $text = ($items | ForEach-Object {
        ($_ -replace '\*\*', '' -replace '`', '' -replace '\[([^\]]+)\]\([^)]*\)', '$1')
    }) -join "`n"
    $text = $text.Trim()
    if ($text.Length -gt 480) { $text = $text.Substring(0, 477) + '…' }
    $text
}

function New-LatestJson {
    param([string]$Ver, [string]$Url, [string]$NoteBody)
    $setup = Join-Path $Root "dist_setup\MineLight-Setup-$Ver.exe"
    if (-not (Test-Path -LiteralPath $setup)) { return $null }
    $file = Get-Item -LiteralPath $setup
    $finalUrl = if ($Url) { $Url } else { "https://github.com/OWNER/REPO/releases/download/v$Ver/MineLight-Setup-$Ver.exe" }
    $body = if ($NoteBody) { $NoteBody } else { Get-ChangelogNotes $Ver }
    $manifest = [ordered]@{
        version = $Ver
        date    = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        url     = $finalUrl
        size    = $file.Length
        sha256  = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash
        notes   = $body
    }
    $outPath = Join-Path $Root 'dist_setup\latest.json'
    Set-Content -LiteralPath $outPath -Value ($manifest | ConvertTo-Json -Depth 3) -Encoding UTF8
    $outPath
}

# --------------------------------------- 2c. -ManifestOnly：只重写描述文件
if ($ManifestOnly) {
    Write-Step '只重建 latest.json（不打包）'
    $out = New-LatestJson -Ver $appVer -Url $UpdateUrl -NoteBody $Notes
    if (-not $out) {
        throw "没有 dist_setup\MineLight-Setup-$appVer.exe，先跑一次完整发版再来。"
    }
    Write-Ok $out
    Get-Content -LiteralPath $out -Encoding UTF8 | ForEach-Object { "    $_" }
    exit 0
}

$py = Resolve-Python $Python
Write-Ok "python = $py"

# ------------------------------------------------------------------ 3. 清场
Write-Step '清理上一轮产物'
foreach ($d in 'build_qt', 'build_portable', 'dist_qt', 'dist_portable') {
    $p = Join-Path $Root $d
    if (Test-Path -LiteralPath $p) {
        Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue
        Write-Ok "删 $d"
    }
}

# ------------------------------------------------------- 4a. onedir（绿色版）
Write-Step '打 onedir（绿色目录版，安装包用这份做负载）'
$env:ML_ONEFILE = '0'
$sw = [Diagnostics.Stopwatch]::StartNew()
& $py -m PyInstaller --noconfirm --distpath (Join-Path $Root 'dist_qt') --workpath (Join-Path $Root 'build_qt') (Join-Path $Root 'MineLightQt.spec')
if ($LASTEXITCODE -ne 0) { throw "onedir 打包失败，翻 build_qt\ 里的日志。" }
Write-Ok ("onedir 完成，{0:N1}s" -f $sw.Elapsed.TotalSeconds)

# ------------------------------------------------------ 4b. onefile（便携版）
Write-Step '打 onefile（单文件便携版）'
$env:ML_ONEFILE = '1'
$sw.Restart()
& $py -m PyInstaller --noconfirm --distpath (Join-Path $Root 'dist_portable') --workpath (Join-Path $Root 'build_portable') (Join-Path $Root 'MineLightQt.spec')
if ($LASTEXITCODE -ne 0) { throw "onefile 打包失败。" }
Write-Ok ("onefile 完成，{0:N1}s" -f $sw.Elapsed.TotalSeconds)
Remove-Item Env:\ML_ONEFILE -ErrorAction SilentlyContinue

# 便携版改名带上版本号，方便区分
$oneRaw = Join-Path $Root 'dist_portable\MineLightQt.exe'
$oneOut = Join-Path $Root "dist_portable\MineLight-$appVer.exe"
if (Test-Path -LiteralPath $oneRaw) { Move-Item -LiteralPath $oneRaw -Destination $oneOut -Force }

# ---------------------------------------------------- 5. 文档跟着负载走一份
Write-Step '把说明文档放进绿色版目录'
foreach ($doc in 'README-Qt.md', 'CHANGELOG.md') {
    $s = Join-Path $Root $doc
    if (Test-Path -LiteralPath $s) {
        Copy-Item -LiteralPath $s -Destination (Join-Path $Root 'dist_qt\MineLightQt') -Force
        Write-Ok $doc
    }
}

# -------------------------------------------------------------- 6. 安装包
if (-not $SkipSetup) {
    Write-Step '编译安装包'
    $iscc = 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
    if (-not (Test-Path -LiteralPath $iscc)) {
        Write-Warn2 "没找到 $iscc，跳过安装包（装好 Inno Setup 6 再来，或用 -SkipSetup 显式跳过）。"
    } else {
        $sw.Restart()
        & $iscc /Q (Join-Path $Root 'installer.iss')
        if ($LASTEXITCODE -ne 0) { throw "ISCC 编译失败，退出码 $LASTEXITCODE。" }
        Write-Ok ("安装包完成，{0:N1}s" -f $sw.Elapsed.TotalSeconds)
    }
}

# ---------------------------------------------------------- 6b. 便携 zip
Write-Step '压便携 zip（绿色目录版整包）'
$zipOut = Join-Path $Root "dist_portable\MineLight-$appVer-portable.zip"
if (Test-Path -LiteralPath $zipOut) { Remove-Item -LiteralPath $zipOut -Force }
$sw.Restart()
Compress-Archive -LiteralPath (Join-Path $Root 'dist_qt\MineLightQt') `
    -DestinationPath $zipOut -CompressionLevel Optimal
Write-Ok ("便携 zip 完成，{0:N1}s，{1:N1} MB" -f $sw.Elapsed.TotalSeconds,
          ((Get-Item -LiteralPath $zipOut).Length / 1MB))

# --------------------------------------------------------------- 7. 清单
Write-Step '产物清单'
function Show-Artifact([string]$Label, [string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $f = Get-Item -LiteralPath $Path
    $h = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    [pscustomobject]@{
        产物   = $Label
        大小   = '{0:N1} MB' -f ($f.Length / 1MB)
        字节   = $f.Length
        修改   = $f.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')
        SHA256 = $h
    }
}

$rows = @()
$rows += Show-Artifact '单文件便携版' $oneOut
$rows += Show-Artifact '安装包'       (Join-Path $Root "dist_setup\MineLight-Setup-$appVer.exe")
$rows += Show-Artifact '便携 zip'     $zipOut

$dirSize = (Get-ChildItem -LiteralPath (Join-Path $Root 'dist_qt\MineLightQt') -Recurse -File |
            Measure-Object Length -Sum)
$fileCount = (Get-ChildItem -LiteralPath (Join-Path $Root 'dist_qt\MineLightQt') -Recurse -File).Count
Write-Host ''
Write-Host ("绿色目录版  {0:N1} MB / {1} 个文件  (dist_qt\MineLightQt)" -f ($dirSize.Sum / 1MB), $fileCount)
foreach ($r in $rows) {
    Write-Host ''
    Write-Host ("{0}  {1}" -f $r.产物, $r.大小) -ForegroundColor Green
    Write-Host ("  {0}" -f $r.SHA256)
    Write-Host ("  {0}" -f $r.修改)
}

# ------------------------------------------------------ 8. latest.json
Write-Step '生成 latest.json（远程更新读的描述文件）'
$out = New-LatestJson -Ver $appVer -Url $UpdateUrl -NoteBody $Notes
if ($out) {
    Write-Ok $out
    if ($UpdateUrl) {
        Write-Host '  url 用的是 -UpdateUrl 给的真实地址，跟安装包一起传上去就能用。' -ForegroundColor DarkGray
    } else {
        Write-Host '  把 url 里的 OWNER/REPO 换成自己的仓库，跟安装包一起传到 GitHub Release。' -ForegroundColor DarkGray
    }
    Write-Host '  只改地址或说明、不想重新打包：.\release.ps1 -ManifestOnly -UpdateUrl https://…' -ForegroundColor DarkGray
} else {
    Write-Warn2 '没有安装包，latest.json 跳过（可照 latest.json.example 手写，或用 -ManifestOnly 重建）。'
}

Write-Host ''
Write-Step '下一步'
Write-Host @"
  1) 用手上的 config.json 覆盖 dist_qt\MineLightQt\（打包产物默认没有配置）
  2) 绿色版要更新到部署目录的话，先关掉进程再 robocopy /MIR
  3) 别忘了把 dist_qt\ 里那份 main.py 换成源码的 qt\main.py（打包时打进去的是副本）
  4) 更新 README-Qt.md 里的体积数字和 CHANGELOG.md 的条目
"@ -ForegroundColor DarkGray
