# 修复「打包后的 SourceCraft 启动即报 PYI-xxxx Could not create temporary directory」
#
# 症状：
#   dist\SourceCraft\SourceCraft.exe 主界面能起来，但依赖检查弹窗报
#   yt-dlp.exe 无法启动：... [PYI-4976:ERROR] Could not create temporary directory!
#
# 根因（实测确认）：
#   E:\sourcecraft 被沙箱类工具（DSH / Codex）当成了工作区，整棵树被打上
#       Mandatory Label\Low Mandatory Level:(OI)(CI)(NW)
#       Everyone:(CI)(DENY)(S,DC)          <- 在根目录上，显式 ACE
#   随包的 yt-dlp.exe 是 PyInstaller 单文件程序，启动时要在 %TEMP% 里解包自己，
#   解包前要拿一个带 SYNCHRONIZE 的目录句柄——被上面那条 DENY 拒掉，
#   于是报 PYI-xxxx、退出码 -1。主程序是 onedir 打包，不用解包，所以界面能起。
#
# 修法（两步，缺一不可）：
#   1) 删根目录上 Everyone 的显式 DENY ACE（子项继承的会跟着失效）
#   2) 只把 dist 子树的完整性标签刷成 Medium
#      —— 项目根保持 Low！那是沙箱会话还能写工作区的前提，刷掉反而没法开发。
#
# 用法（管理员 PowerShell）：
#   .\scripts\fix_sandbox_acl.ps1
#   .\scripts\fix_sandbox_acl.ps1 -Root E:\sourcecraft -Dist E:\sourcecraft\dist\SourceCraft
#
# 日常不用手动跑：build_all.py 打包结束时已经自动执行同样的清理。

[CmdletBinding()]
param(
    [string]$Root = "E:\sourcecraft",
    [string]$Dist = "E:\sourcecraft\dist\SourceCraft"
)

$ErrorActionPreference = "Stop"

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-Label([string]$path) {
    (icacls $path | Select-String -Pattern "Mandatory Level|强制标签").Line
}

if (-not (Test-Admin)) {
    Write-Host "需要管理员权限：开始菜单搜 PowerShell → 右键「以管理员身份运行」。" -ForegroundColor Red
    exit 1
}
if (-not (Test-Path -LiteralPath $Root)) { Write-Host "根目录不存在：$Root" -ForegroundColor Red; exit 1 }
if (-not (Test-Path -LiteralPath $Dist)) { Write-Host "dist 目录不存在：$Dist" -ForegroundColor Red; exit 1 }

Write-Host "`n[before]" -ForegroundColor Cyan
Write-Host ("  root : " + (Get-Label $Root))
Write-Host ("  dist : " + (Get-Label $Dist))

Write-Host "`n[1/2] 删除根目录上 Everyone 的显式 DENY ACE ..." -ForegroundColor Cyan
$out = icacls $Root /remove:d "Everyone" 2>&1
Write-Host ("  " + ($out -join " "))

Write-Host "[2/2] 只把 dist 子树刷成 Medium 完整性（项目根保持 Low）..." -ForegroundColor Cyan
icacls $Dist /setintegritylevel "(OI)(CI)Medium" /T /C /Q 2>&1 | Out-Null
Write-Host "  done"

Write-Host "`n[after]" -ForegroundColor Cyan
Write-Host ("  root : " + (Get-Label $Root))
Write-Host ("  dist : " + (Get-Label $Dist))
Write-Host ("  残留 Low（dist 子树应为 0）: " + (icacls $Dist /T /C 2>$null | Select-String "Low Mandatory").Count)

Write-Host "`n[冒烟] yt-dlp.exe --version（应输出版本号，退出码 0）" -ForegroundColor Cyan
& (Join-Path $Dist "_internal\yt-dlp.exe") --version
$rc = $LASTEXITCODE
Write-Host "退出码：$rc"

if ($rc -eq 0) {
    Write-Host "`n[OK] 已修好，直接运行 $Dist\SourceCraft.exe" -ForegroundColor Green
} else {
    Write-Host "`n[FAIL] yt-dlp 仍起不来，检查是否还有父级 DENY ACE 或杀软拦截。" -ForegroundColor Red
    exit 1
}
