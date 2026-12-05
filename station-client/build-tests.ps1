param(
    [string]$OutDir = "$PSScriptRoot\release"
)

# 客户端落盘逻辑自检：编译 Outputs.cs + FileReady.cs + 测试入口，跑一遍断言。
# 不依赖 WinForms/Sharp7，可在无界面的构建机上跑（CI 用）。

$ErrorActionPreference = "Stop"
$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { throw "Cannot find .NET Framework 4.8 compiler: $csc" }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$refs = @("System.dll", "System.Core.dll")
$sources = @(
    "$PSScriptRoot\Outputs.cs",
    "$PSScriptRoot\FileReady.cs",
    "$PSScriptRoot\StationClient.Tests.cs"
)
$exe = Join-Path $OutDir "AipStation.Tests.exe"
$args = @("/nologo", "/target:exe", "/platform:anycpu", "/optimize+", "/out:$exe") +
    ($refs | ForEach-Object { "/r:$_" }) + $sources

& $csc $args
if ($LASTEXITCODE -ne 0) { throw "Test build failed (exit $LASTEXITCODE)" }

& $exe
if ($LASTEXITCODE -ne 0) { throw "Tests failed (exit $LASTEXITCODE)" }
Write-Host "OK: $exe"
