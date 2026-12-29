# 打包 MineLight Qt 版（onedir，绿色目录版）。
# 用法：pwsh -c "& .\build_qt.ps1"   （别用 powershell -File，UTF-8 无 BOM 会被当 ANSI 读）
#
# 2026-12-29 起改成走 MineLightQt.spec：图标、文件属性里的版本号、要剔除的 36 MB
# 运行时组件全写在 spec 里，这里只负责挑 python 和指定输出目录。
# 要出全套（单文件版 + 便携 zip + 安装包 + SHA256 清单），用 .\release.ps1。

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $here

$py = "C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\python.exe"
if (-not (Test-Path $py)) {
    $py = "python"
}
$env:PATH = (Split-Path $py) + ";" + $env:PATH
Write-Host "使用 Python：$py"

$env:ML_ONEFILE = '0'
& $py -m PyInstaller --noconfirm `
    --distpath "$here\dist_qt" `
    --workpath "$here\build_qt" `
    "$here\MineLightQt.spec"

if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败（$LASTEXITCODE）" }

$m = Get-ChildItem -LiteralPath "$here\dist_qt\MineLightQt" -Recurse -File | Measure-Object Length -Sum
Write-Host ("打包完成：{0}\dist_qt\MineLightQt（{1:N1} MB / {2} 个文件）" -f $here, ($m.Sum / 1MB), $m.Count)
