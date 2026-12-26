# 构建脚本：构建前端 -> PyInstaller 打包 -> NSIS 生成安装包
#
# 用法：
#   .\build.ps1                          完整构建（前端 + 应用 + 安装包）
#   .\build.ps1 -EngineDir <tela目录>    把现有 tela 引擎一并打进安装包
#   .\build.ps1 -SkipWeb                 复用 web\dist，仅重打应用与安装包
#   .\build.ps1 -SkipApp                 复用 dist\TelaDesktop，仅重打安装包（需先用 -NoInstaller 或 -KeepApp 保留）
#   .\build.ps1 -NoInstaller             只构建 dist\TelaDesktop
#   .\build.ps1 -KeepApp                 安装包构建完成后保留 dist\TelaDesktop（默认删除，dist 只留安装包）
#   .\build.ps1 -Clean                   清理中间产物后重建
[CmdletBinding()]
param(
    [switch]$SkipWeb,
    [switch]$SkipApp,
    [switch]$NoInstaller,
    [switch]$KeepApp,
    [switch]$Clean,
    [string]$Version = "0.18.2",
    [string]$EngineDir = ""
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

$Web      = Join-Path $Root "web"
$Dist     = Join-Path $Root "dist"
$Build    = Join-Path $Root "build"
$Payload  = Join-Path $Build "payload"
$EnginePayload = Join-Path $Payload "engines\tela"
$AppDir   = Join-Path $Dist "TelaDesktop"
$Setup    = Join-Path $Dist "TelaDesktop-Setup-$Version.exe"
if (-not $EngineDir -and $env:TELA_ENGINE_SOURCE) { $EngineDir = $env:TELA_ENGINE_SOURCE }
# 发布副本必须位于开发工作区之外：工作区目录带有沙箱 ACL，
# 安装包在其中双击会触发 NSIS "Error writing temporary file"。
$ReleaseDir = if ($env:TELASTUDIO_RELEASE_DIR) { $env:TELASTUDIO_RELEASE_DIR } else { "F:\TelaStudio-发布" }

function Write-Step($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  [OK] $msg" -ForegroundColor Green }
function Write-Warn2($msg){ Write-Host "  [!!] $msg" -ForegroundColor Yellow }
function Assert-File($path, $hint) {
    if (-not (Test-Path $path)) { throw "缺少文件：$path`n$hint" }
}
function Find-Tool($candidates) {
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    return $null
}

# ---------------------------------------------------------------- 版本一致性
Write-Step "校验版本号"
$initPy = Join-Path $Root "app\__init__.py"
$pkgJson = Join-Path $Web "package.json"
Assert-File $initPy "缺少 app\__init__.py"
Assert-File $pkgJson "缺少 web\package.json"
$appVersion = [regex]::Match((Get-Content $initPy -Raw), '__version__\s*=\s*"([^"]+)"').Groups[1].Value
$webVersion = (Get-Content $pkgJson -Raw | ConvertFrom-Json).version
if ($appVersion -ne $Version -or $webVersion -ne $Version) {
    throw "版本号不一致：-Version=$Version，app=$appVersion，web=$webVersion"
}
Write-Ok "版本 $Version（app / web / 安装包一致）"

# ---------------------------------------------------------------- 0. 清理
if ($Clean) {
    Write-Step "清理中间产物"
    foreach ($p in @($Build, $Dist)) {
        if (Test-Path $p) { Remove-Item $p -Recurse -Force -ErrorAction SilentlyContinue }
    }
    Write-Ok "已清理 build\ 与 dist\"
}
New-Item -ItemType Directory -Force -Path $Dist, $Build, $Payload | Out-Null

# PyInstaller 版本资源（与安装包、应用版本一致）
$versionTemplate = Join-Path $Root "installer\version_info.txt"
Assert-File $versionTemplate "缺少 installer\version_info.txt"
$versionInfo = Get-Content $versionTemplate -Raw
$parts = $Version.Split('.')
if ($parts.Count -lt 3) { throw "版本号必须是 x.y.z：$Version" }
$versionTuple = "($($parts[0]), $($parts[1]), $($parts[2]), 0)"
$versionInfo = $versionInfo.Replace("@APP_VERSION_TUPLE@", $versionTuple).Replace("@APP_VERSION@", $Version)
[System.IO.File]::WriteAllText(
    (Join-Path $Build "version_info.txt"),
    $versionInfo,
    (New-Object System.Text.UTF8Encoding($false)))
Write-Ok "build\version_info.txt 已生成"

# ---------------------------------------------------------------- 引擎载荷
if ($EngineDir) {
    Write-Step "准备内置引擎"
    $src = (Resolve-Path $EngineDir).Path
    $engineExe = Find-Tool @(
        (Join-Path $src "tela.exe"),
        (Join-Path $src "bin\tela.exe")
    )
    if (-not $engineExe) {
        $engineExe = Get-ChildItem $src -Recurse -Filter "tela.exe" -File -ErrorAction SilentlyContinue |
                     Select-Object -First 1 -ExpandProperty FullName
    }
    Assert-File $engineExe "引擎目录中未找到 tela.exe：$src"

    $engineOut = & $engineExe --version 2>&1 | Out-String
    $engineVersion = [regex]::Match($engineOut, '(\d+\.\d+\.\d+)').Groups[1].Value
    if (-not $engineVersion) { throw "无法从 tela --version 解析版本号：$engineOut" }

    if (Test-Path $EnginePayload) { Remove-Item $EnginePayload -Recurse -Force }
    $engineDest = Join-Path $EnginePayload "versions\$engineVersion"
    New-Item -ItemType Directory -Force -Path $engineDest | Out-Null

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # robocopy 用退出码表达结果
    try {
        & robocopy $src $engineDest /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
        $robocopyExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($robocopyExit -ge 8) { throw "复制引擎失败（robocopy 退出码 $robocopyExit）" }
    if (-not (Test-Path (Join-Path $engineDest "tela.exe")) -and
        -not (Test-Path (Join-Path $engineDest "bin\tela.exe"))) {
        throw "引擎复制后未找到 tela.exe：$engineDest"
    }

    $engineMb = [math]::Round(((Get-ChildItem $EnginePayload -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
    Write-Ok "tela $engineVersion -> build\payload\engines\tela（$engineMb MB）"
} else {
    if (Test-Path $EnginePayload) { Remove-Item $EnginePayload -Recurse -Force }
    Write-Ok "未指定 -EngineDir，安装包不内置引擎（首次启动可在应用内下载）"
}

# ---------------------------------------------------------------- 1. 前端
if (-not $SkipWeb) {
    Write-Step "构建前端"
    $pnpm = Get-Command pnpm -ErrorAction SilentlyContinue
    if (-not $pnpm) { throw "未找到 pnpm，请先安装 Node.js 18+ 并启用 pnpm" }

    Push-Location $Web
    $webLog = Join-Path $Build "web-build.log"
    if (Test-Path $webLog) { Remove-Item $webLog -Force }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # pnpm 把脚本命令行写到 stderr
    try {
        & pnpm install --reporter=append-only *> $webLog
        $installExit = $LASTEXITCODE
        if ($installExit -eq 0) {
            & pnpm build *>> $webLog
            $buildExit = $LASTEXITCODE
        } else {
            $buildExit = -1
        }
    } finally {
        $ErrorActionPreference = $prevEap
        Pop-Location
    }
    if ($installExit -ne 0) {
        Get-Content $webLog -Tail 20 | ForEach-Object { Write-Host "  $_" }
        throw "pnpm install 失败（退出码 $installExit）"
    }
    if ($buildExit -ne 0) {
        Get-Content $webLog -Tail 30 | ForEach-Object { Write-Host "  $_" }
        throw "pnpm build 失败（退出码 $buildExit）"
    }
    Assert-File (Join-Path $Web "dist\index.html") "前端构建未产出 index.html"
    Write-Ok "web\dist 已生成"
} else {
    Write-Step "跳过前端（-SkipWeb）"
    Assert-File (Join-Path $Web "dist\index.html") "web\dist 不存在，无法跳过前端构建"
    Write-Ok "复用现有 web\dist"
}

# ---------------------------------------------------------------- 2. PyInstaller
if (-not $SkipApp) {
    Write-Step "PyInstaller 打包应用"
    $spec = Join-Path $Root "TelaDesktop.spec"
    Assert-File $spec "缺少 TelaDesktop.spec"

    # A previously built app that is still running holds logs\*.log open and
    # makes the delete below fail. Reap anything running from the directory we
    # are about to replace (matched by path, so a copy elsewhere is untouched).
    $running = Get-Process -Name "TelaDesktop" -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($AppDir, [StringComparison]::OrdinalIgnoreCase) }
    foreach ($proc in $running) {
        Write-Warn2 "上一次构建的进程仍在运行（pid $($proc.Id)），正在结束"
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($running) { Start-Sleep -Milliseconds 500 }

    if (Test-Path $AppDir) { Remove-Item $AppDir -Recurse -Force }

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # PyInstaller 往 stderr 写日志
    try {
        & python -m PyInstaller `
            --noconfirm --clean `
            --distpath $Dist `
            --workpath (Join-Path $Build "pyinstaller") `
            $spec 2>&1 | ForEach-Object { Write-Host "  $_" }
        $pyiExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($pyiExit -ne 0) { throw "PyInstaller 打包失败（退出码 $pyiExit）" }

    Assert-File (Join-Path $AppDir "TelaDesktop.exe") "PyInstaller 未生成 TelaDesktop.exe"
    # .NET Framework 会把某些位置（网络盘、被标记为 Internet 区域的目录）上的程序集
    # 当作远程加载并拒绝解析，pythonnet 的 Python.Runtime.dll 因此加载失败，
    # 表现为「WebView2 窗口创建失败」并降级到浏览器。随 exe 附带 app.config，
    # 显式允许从远程位置加载该程序集（应用只加载自身目录内的 DLL）。
    $appConfig = Join-Path $Root "installer\TelaDesktop.exe.config"
    Assert-File $appConfig "缺少 installer\TelaDesktop.exe.config"
    Copy-Item $appConfig (Join-Path $AppDir "TelaDesktop.exe.config") -Force
    $sizeMb = [math]::Round(((Get-ChildItem $AppDir -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
    Write-Ok "dist\TelaDesktop 已生成（$sizeMb MB）"
} else {
    Write-Step "跳过 PyInstaller（-SkipApp）"
    Assert-File (Join-Path $AppDir "TelaDesktop.exe") "dist\TelaDesktop 不存在，无法跳过打包"
    Write-Ok "复用现有 dist\TelaDesktop"
}

# ---------------------------------------------------------------- 3. 冒烟测试
Write-Step "冒烟测试（--smoke-test）"
$exe = Join-Path $AppDir "TelaDesktop.exe"
$smokeJson = Join-Path $Build "smoke.json"
if (Test-Path $smokeJson) { Remove-Item $smokeJson -Force }
$env:TELA_DATA_DIR = Join-Path $Build "smoke-data"
$smokeStdout = Join-Path $Build "smoke.stdout.txt"
$smokeStderr = Join-Path $Build "smoke.stderr.txt"
try {
    $smokeProc = Start-Process -FilePath $exe `
        -ArgumentList @("--smoke-test", "--smoke-out", $smokeJson) `
        -Wait -PassThru -NoNewWindow `
        -RedirectStandardOutput $smokeStdout `
        -RedirectStandardError $smokeStderr
    $smokeExit = $smokeProc.ExitCode
} finally {
    Remove-Item Env:\TELA_DATA_DIR -ErrorAction SilentlyContinue
}
if ($smokeExit -ne 0) {
    Write-Warn2 (Get-Content $smokeStderr -Raw -ErrorAction SilentlyContinue)
    throw "打包产物冒烟测试失败（退出码 $smokeExit）"
}
Assert-File $smokeJson "冒烟测试未写出结果文件"
$smoke = Get-Content $smokeJson -Raw | ConvertFrom-Json
if (-not $smoke.ok) { throw "冒烟测试结果异常：$($smoke | ConvertTo-Json -Depth 4)" }
Write-Ok "HTTP 健康检查通过（pid $($smoke.health.pid)，端口 $($smoke.health.port)）"
Write-Ok "引擎状态：active=$($smoke.engine.active)，installable=$($smoke.engine.installable)"
if ($smoke.hardware) {
    Write-Ok "硬件：$($smoke.hardware.gpu.name)（$($smoke.hardware.readiness.level) · 驱动 $($smoke.hardware.gpu.driver)）"
}

# The bootloader is a launcher: -Wait returns when it exits, which can be before
# the real GUI process does. A straggler keeps dist\TelaDesktop\logs\*.log open
# and the next build then fails to remove $AppDir, so reap anything still running
# from the freshly built exe (never a user's own copy elsewhere).
$stragglers = Get-Process -Name "TelaDesktop" -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq $exe }
foreach ($proc in $stragglers) {
    Write-Warn2 "冒烟测试残留进程 pid $($proc.Id)，正在结束"
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
}
if ($stragglers) { Start-Sleep -Milliseconds 500 }

if ($NoInstaller) {
    Write-Host "`n构建完成（未生成安装包）。" -ForegroundColor Green
    Write-Host "  应用: $exe"
    exit 0
}

# ---------------------------------------------------------------- 4. NSIS
Write-Step "生成安装包"
$NsisExe = Find-Tool @(
    (Join-Path $Root ".tmp\nsis\Bin\makensis.exe"),
    (Join-Path $Root "..\win-demo-app\.tmp\nsis\Bin\makensis.exe"),
    "C:\Program Files (x86)\NSIS\makensis.exe",
    "C:\Program Files\NSIS\makensis.exe"
)
if (-not $NsisExe) { throw "未找到 makensis.exe：请安装 NSIS 3.x 或将其放入 .tmp\nsis\Bin" }

# makensis 会在 TEMP 中创建 mmap 文件。当前沙箱环境下，直接从工作区
# 运行 makensis 会报 "Can't open output file" / "error creating mmap"，
# 因此把整个 NSIS 安装复制到工作区外的临时目录再运行。
$MkTemp = Join-Path ([System.IO.Path]::GetTempPath()) "tela-studio-mk"
if (Test-Path $MkTemp) { Remove-Item $MkTemp -Recurse -Force -ErrorAction SilentlyContinue }
New-Item -ItemType Directory -Force -Path $MkTemp | Out-Null

$NsisBin = Split-Path $NsisExe -Parent
$NsisRoot = if ((Split-Path $NsisBin -Leaf) -ieq "Bin") { Split-Path $NsisBin -Parent } else { $NsisBin }
$NsisCopy = Join-Path $MkTemp "nsis"
Copy-Item $NsisRoot $NsisCopy -Recurse -Force
$MkExe = Find-Tool @(
    (Join-Path $NsisCopy "Bin\makensis.exe"),
    (Join-Path $NsisCopy "makensis.exe")
)
if (-not $MkExe) { throw "复制 NSIS 后未找到 makensis.exe：$NsisCopy" }

$savedTemp = $env:TEMP
$savedTmp  = $env:TMP
$env:TEMP = $MkTemp
$env:TMP  = $MkTemp
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"   # makensis 往 stderr 写进度与警告
Push-Location (Join-Path $Root "installer")
try {
    $version4 = "$Version.0"
    $nsisLog = & $MkExe /V2 "/DAPP_VERSION=$Version" "/DAPP_VERSION4=$version4" "installer.nsi" 2>&1
    $nsisExit = $LASTEXITCODE
} finally {
    Pop-Location
    $ErrorActionPreference = $prevEap
    $env:TEMP = $savedTemp
    $env:TMP  = $savedTmp
}
if ($nsisExit -ne 0) {
    $nsisLog | Select-Object -Last 30 | ForEach-Object { Write-Host "  $_" }
    throw "makensis 失败（退出码 $nsisExit）"
}

Assert-File $Setup "安装包未生成"
$setupMb = [math]::Round((Get-Item $Setup).Length / 1MB, 1)
Write-Ok "$Setup（$setupMb MB）"

# 同步一份到工作区之外，供直接双击安装
try {
    if (-not (Test-Path $ReleaseDir)) { New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null }
    $released = Join-Path $ReleaseDir (Split-Path $Setup -Leaf)
    Copy-Item $Setup $released -Force
    Write-Ok "发布副本 $released"
} catch {
    Write-Warn2 "无法写入发布目录 ${ReleaseDir}：$($_.Exception.Message)"
    Write-Warn2 "请手动把安装包复制到工作区之外再双击，否则可能报 NSIS 临时文件错误。"
}

# dist\TelaDesktop 只是 NSIS 的输入目录；构建完成后从产物目录移除，dist 只保留安装包。
# 需要运行免安装目录做冒烟/调试时，用 -NoInstaller 或 -KeepApp。
if (-not $KeepApp -and (Test-Path $AppDir)) {
    Remove-Item $AppDir -Recurse -Force
    Write-Ok "已移除免安装目录（dist 只保留安装包）"
}

Write-Host "`n构建完成。" -ForegroundColor Green
Write-Host "  安装包: $Setup"
Write-Host "  双击用: $(Join-Path $ReleaseDir (Split-Path $Setup -Leaf))"
if ($KeepApp) { Write-Host "  应用  : $exe" }
