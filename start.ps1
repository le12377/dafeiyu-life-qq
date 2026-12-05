<#
.SYNOPSIS
    大肥鱼一键启动包 Windows PowerShell 入口（兼容 Windows PowerShell 5.1 与 PowerShell 7+）。
.EXAMPLE
    .\start.ps1
    .\start.ps1 detect
    .\start.ps1 setup --non-interactive --profile full-local
#>

$ErrorActionPreference = 'Stop'
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$EntryPy = Join-Path $RootDir 'dafeiyu.py'

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    [Console]::InputEncoding = [System.Text.Encoding]::UTF8
} catch {
    # Non-interactive / headless environment without an attached console handle
}

$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue

$IsJsonMode = $false
foreach ($a in $args) {
    if ($a -eq '--json') { $IsJsonMode = $true; break }
}

function Write-BootstrapLog {
    param([string]$Message, [string]$Color = 'Cyan')
    if ($IsJsonMode) {
        [Console]::Error.WriteLine($Message)
    } else {
        Write-Host $Message -ForegroundColor $Color
    }
}

function Get-RealCommandPath {
    param([string]$Name)
    $cmd = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cmd -or -not $cmd.Source) { return $null }
    # Skip Windows 10/11 Microsoft Store app-execution alias stubs that fail with NativeCommandError
    if ($cmd.Source -like '*\Microsoft\WindowsApps\*') { return $null }
    return $cmd.Source
}

function Test-Python39Plus {
    param([string]$Exe, [string[]]$PrefixArgs = @())
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @PrefixArgs -c "import sys; print(1 if sys.version_info >= (3, 9) else 0)" 2>$null
        return ($LASTEXITCODE -eq 0 -and (($out -join '').Trim() -eq '1'))
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Pause-OnInteractiveError {
    param([int]$Code, [int]$ArgCount)
    if ($Code -ne 0 -and $ArgCount -eq 0) {
        try {
            if (-not [Console]::IsInputRedirected) {
                Write-Host ''
                Read-Host '启动出错，按回车键退出' | Out-Null
            }
        } catch {
            # Non-interactive host
        }
    }
}

function Run-EntryAndExit {
    param([string]$Exe, [string[]]$ToolArgs, [int]$OrigArgCount)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $Exe @ToolArgs
    $rc = [int]$LASTEXITCODE
    $ErrorActionPreference = $prev
    Pause-OnInteractiveError -Code $rc -ArgCount $OrigArgCount
    exit $rc
}

# 1. Prefer existing real Python >= 3.9 (skip WindowsApps Store stubs)
$pyLauncher = Get-RealCommandPath 'py'
if ($pyLauncher -and (Test-Python39Plus -Exe $pyLauncher -PrefixArgs @('-3'))) {
    Run-EntryAndExit -Exe $pyLauncher -ToolArgs (@('-3', $EntryPy) + $args) -OrigArgCount $args.Count
}
$pythonBin = Get-RealCommandPath 'python'
if ($pythonBin -and (Test-Python39Plus -Exe $pythonBin)) {
    Run-EntryAndExit -Exe $pythonBin -ToolArgs (@($EntryPy) + $args) -OrigArgCount $args.Count
}
$python3Bin = Get-RealCommandPath 'python3'
if ($python3Bin -and (Test-Python39Plus -Exe $python3Bin)) {
    Run-EntryAndExit -Exe $python3Bin -ToolArgs (@($EntryPy) + $args) -OrigArgCount $args.Count
}

# 2. Fallback: use or bootstrap uv to run Python 3.12 automatically
$uvExe = Get-RealCommandPath 'uv'
if (-not $uvExe) {
    foreach ($cand in @(
        (Join-Path $env:USERPROFILE '.local\bin\uv.exe'),
        (Join-Path $env:USERPROFILE '.cargo\bin\uv.exe')
    )) {
        if (Test-Path $cand) { $uvExe = $cand; break }
    }
}

if (-not $uvExe) {
    Write-BootstrapLog '[INFO] 未检测到 Python 3.9+，正在通过 TLS 1.2 自动安装 uv 以拉取独立 Python 3.12 ...' 'Cyan'
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $uvInstallScript = Invoke-RestMethod -Uri 'https://astral.sh/uv/install.ps1'
        if ($IsJsonMode) {
            Invoke-Expression $uvInstallScript *> $null
        } else {
            Invoke-Expression $uvInstallScript
        }
    } catch {
        Write-BootstrapLog "[FAIL] 自动引导 uv 失败: $_" 'Red'
    }
    foreach ($cand in @(
        (Join-Path $env:USERPROFILE '.local\bin\uv.exe'),
        (Join-Path $env:USERPROFILE '.cargo\bin\uv.exe')
    )) {
        if (Test-Path $cand) { $uvExe = $cand; break }
    }
}

if ($uvExe) {
    $uvDir = Split-Path -Parent $uvExe
    if ($uvDir -and ($env:Path -notlike "*$uvDir*")) {
        $env:Path = "$uvDir;$env:Path"
    }
    $uvArgs = if ($IsJsonMode) {
        @('run', '--quiet', '--python', '3.12', $EntryPy) + $args
    } else {
        @('run', '--python', '3.12', $EntryPy) + $args
    }
    Run-EntryAndExit -Exe $uvExe -ToolArgs $uvArgs -OrigArgCount $args.Count
}

Write-BootstrapLog '[FAIL] 未找到可用的 Python 3.9+ 或 uv。请先安装 Python 3.12: https://www.python.org/downloads/' 'Red'
Pause-OnInteractiveError -Code 1 -ArgCount $args.Count
exit 1
