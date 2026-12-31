<#
.SYNOPSIS
    MineLight 回归测试总入口。跑完在 tests\_out\ 留一份完整输出。

.DESCRIPTION
    这些脚本原先散在 %TEMP% 里，随手写的、路径写死。现在统一收在 tests\，
    源码根靠 __file__ 自己算，不再依赖某台机器的绝对路径。

    分三组，默认只跑第一组：

      默认（快，约 20s）   静态扫描 / 对抗输入 63 例 / 配置读写往返 / Zip Slip 防护
      -Gui（要桌面，2~4 分钟）关窗拦截 / 六页 UI 只读遍历 / 六页 UI 写操作遍历
      -Net（要联网，约 1 分钟）六页 UI 遍历 + 下载源测速

    判定口径：脚本退出码非 0 算失败；脚本正常跑完就算通过。之所以不按
    "发现问题数"判定，是因为前两个脚本本来就是找问题的（audit_bug 一次能
    报几百条编码风格提示，属于预期输出）。真正的结论看 tests\_out\ 里的日志
    和每个脚本自己打印的汇总行。

.PARAMETER Gui
    加上需要真实桌面的 UI 遍历。会真的把窗口弹出来并点一遍按钮。

.PARAMETER Net
    加上联网项。会真的下载、测速。

.PARAMETER Python
    指定 python.exe。不填就自动找带 PySide6 的那个。

.EXAMPLE
    .\tests\run_tests.ps1

.EXAMPLE
    .\tests\run_tests.ps1 -Gui
#>
[CmdletBinding()]
param(
    [switch]$Gui,
    [switch]$Net,
    [string]$Python = ""
)

$ErrorActionPreference = 'Continue'
$Here = $PSScriptRoot
$Root = Split-Path -Parent $Here
$OutDir = Join-Path $Here '_out'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Resolve-Python([string]$Explicit) {
    if ($Explicit) { return $Explicit }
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
        & $c -c "import PySide6" *> $null
        if ($LASTEXITCODE -eq 0) { return $c }
    }
    throw "找不到装了 PySide6 的 Python，请用 -Python 指定。"
}

$py = Resolve-Python $Python
Write-Host "源码根：$Root" -ForegroundColor DarkGray
Write-Host "python：$py" -ForegroundColor DarkGray
Write-Host ''

$cases = @(
    @{ Name = '静态扫描（常见错误模式）'; File = 'audit_bug.py';  Group = 'fast' }
    @{ Name = '对抗输入 63 例';           File = 'bug_smoke.py';  Group = 'fast' }
    @{ Name = '配置读写往返';             File = 'rt_test.py';    Group = 'fast' }
    @{ Name = 'Zip Slip 防护';           File = 'duck_trav.py';  Group = 'fast' }
    @{ Name = '远程更新 28 项';           File = 'update_test.py'; Group = 'fast' }
    @{ Name = '版本自检 35 项';           File = 'selfcheck_test.py'; Group = 'fast' }
    @{ Name = '模组依赖 55 项';           File = 'modcheck_test.py'; Group = 'fast' }
    @{ Name = '全功能巡检 156 项';        File = 'deep_patrol.py'; Group = 'fast' }
    @{ Name = '关窗拦截';                 File = 'close_probe.py'; Group = 'gui' }
    @{ Name = '六页 UI 遍历（只读）';     File = 'ui_all_ro.py';  Group = 'gui' }
    @{ Name = '六页 UI 遍历（写操作）';   File = 'ui_all_rw.py';  Group = 'gui' }
    @{ Name = '六页 UI + 下载源测速';     File = 'ui_all_net.py'; Group = 'net' }
)

$run = $cases | Where-Object {
    $_.Group -eq 'fast' -or ($Gui -and $_.Group -eq 'gui') -or ($Net -and $_.Group -eq 'net')
}

$results = @()
foreach ($c in $run) {
    $path = Join-Path $Here $c.File
    if (-not (Test-Path -LiteralPath $path)) {
        Write-Host ("跳过 {0}：文件不存在" -f $c.File) -ForegroundColor Yellow
        continue
    }
    Write-Host ("跑 {0} ..." -f $c.Name) -ForegroundColor Cyan
    $log = Join-Path $OutDir ($c.File -replace '\.py$', '.log')
    $sw = [Diagnostics.Stopwatch]::StartNew()
    & $py $path *> $log 2>&1
    $code = $LASTEXITCODE
    $sw.Stop()

    # 脚本自己打印的结论行 + 用例级统计（bug_smoke 用 "ok"，rt_test 用 "pass"）
    $raw = Get-Content -LiteralPath $log -Raw -ErrorAction SilentlyContinue
    $nBad = ([regex]::Matches($raw, '"(?:ok|pass)"\s*:\s*false')).Count
    $nGood = ([regex]::Matches($raw, '"(?:ok|pass)"\s*:\s*true')).Count
    $mFail = [regex]::Match($raw, 'failed\s+(\d+)')
    $mExc = [regex]::Match($raw, 'exceptions\s+(\d+)')
    $bits = @()
    if ($nBad + $nGood -gt 0) { $bits += "用例 $($nGood + $nBad) 条，失败 $nBad" }
    if ($mFail.Success) { $bits += "failed $($mFail.Groups[1].Value)" }
    if ($mExc.Success) { $bits += "exceptions $($mExc.Groups[1].Value)" }
    if ($bits.Count -eq 0) { $bits += '无用例统计（见日志）' }
    $results += [pscustomobject]@{
        脚本     = $c.File
        耗时     = '{0:N1}s' -f $sw.Elapsed.TotalSeconds
        退出码   = $code
        结论     = if ($code -ne 0) { '异常退出' } elseif ($nBad -gt 0) { '有用例失败' } else { '通过' }
        摘要     = ($bits -join ' / ')
        _用例失败 = $nBad
    }
}

Write-Host ''
Write-Host '=== 汇总 ===' -ForegroundColor Cyan
$results | Select-Object 脚本, 耗时, 退出码, 结论, 摘要 | Format-Table -AutoSize -Wrap | Out-String -Width 200 | Write-Host

$failed = @($results | Where-Object { $_.退出码 -ne 0 -or $_._用例失败 -gt 0 })
if ($failed.Count -gt 0) {
    Write-Host ("{0} 项没通过（退出码非 0 或用例失败），看 tests\_out\ 里对应日志。" -f $failed.Count) -ForegroundColor Red
    exit 1
}
Write-Host ("全部 {0} 项跑完。" -f $results.Count) -ForegroundColor Green
Write-Host '详细输出在 tests\_out\' -ForegroundColor DarkGray

