# 重新打包 MineLight.exe（文件夹版 / onedir：不解压到临时目录，冷启动更快）
# 用法：pwsh -File .\build_exe.ps1
# 产物：dist_onedir\MineLight\   （MineLight.exe + _internal\）
# 部署：把 dist_onedir\MineLight 下的 MineLight.exe 和 _internal 一起放进部署目录，
#       config.json 等用户数据留在 exe 旁边不动。

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# PyInstaller 默认会探测本机 Tcl/Tk；这台机器的 Python 没装 tcl 脚本库，
# 不指过去会报 tkinter installation is broken 并把 tkinter 排除出 exe。
$tcltk = Join-Path $root "runtime\tcltk"
if (Test-Path -LiteralPath (Join-Path $tcltk "tcl8.6\init.tcl")) {
    $env:TCL_LIBRARY = Join-Path $tcltk "tcl8.6"
    $env:TK_LIBRARY = Join-Path $tcltk "tk8.6"
}

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) {
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "C:\Python313\python.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { $python = $candidate; break }
    }
}
if (-not $python) { throw "no python found" }

Write-Host "使用 Python：$python"

# launcher.py 里这些模块是「点进去才 import」的懒加载，PyInstaller 静态分析看不到，
# 必须手动列出来，否则打出来的 exe 一点下载页就会 ModuleNotFoundError。
$lazy = @("auth", "curseforge", "dropfiles", "fabric", "forge", "launch", "mojang",
          "modpack", "mods", "modsearch", "modupdate", "net", "packs", "quilt", "servers",
          "shaders", "sound", "thumbs", "wallpaper", "worlds")
$hidden = $lazy | ForEach-Object { "--hidden-import=minelight.$_" }

# 自定义背景图用 Pillow 读图/缩放/虚化（minelight\wallpaper.py 里是函数内 import）。
# 把 PIL 整个收齐，免得打出来的 exe 里缺某个图片格式插件（jpg/png/webp 各是独立模块）。
$hidden += @(
    "--hidden-import=PIL.Image",
    "--hidden-import=PIL.ImageTk",
    "--hidden-import=PIL.ImageFilter",
    "--collect-submodules=PIL"
)

& $python -m pip install --upgrade pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple
& $python -m PyInstaller --noconfirm --clean --onedir --windowed `
    --name MineLight `
    --paths "$root" `
    --distpath "$root\dist_onedir" `
    --workpath "$root\build_onedir" `
    --specpath "$root\_dev" `
    --add-data "$root\runtime\tcltk;runtime\tcltk" `
    @hidden `
    "$root\launcher.py"

if ($LASTEXITCODE -ne 0) { throw "pyinstaller build failed" }
$out = Join-Path $root "dist_onedir\MineLight"
if (-not (Test-Path -LiteralPath (Join-Path $out "MineLight.exe"))) { throw "exe not found" }
Write-Host "打包完成：$out"
