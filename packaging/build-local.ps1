param(
    [string]$Version = "2.1.6",
    [string]$RuntimeSource = "D:\jiji-yijiang-local-2.0.0\jiji-yijiang-local-2.0.0",
    [string]$OutputRoot = "D:\jiji-yijiang-releases",
    [switch]$SkipArchive
)

$ErrorActionPreference = "Stop"

$repoRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$runtimeRoot = [System.IO.Path]::GetFullPath($RuntimeSource)
$outputRootFull = [System.IO.Path]::GetFullPath($OutputRoot)
$packageName = "jiji-yijiang-local-$Version"
$stageRoot = [System.IO.Path]::GetFullPath((Join-Path $outputRootFull $packageName))
$zipPath = [System.IO.Path]::GetFullPath((Join-Path $outputRootFull "$packageName.zip"))

if (-not $stageRoot.StartsWith($outputRootFull + [System.IO.Path]::DirectorySeparatorChar)) {
    throw "Unsafe staging path: $stageRoot"
}
if (-not (Test-Path (Join-Path $runtimeRoot "runtime\python.exe"))) {
    throw "Runtime source is missing runtime\python.exe: $runtimeRoot"
}
if (-not (Test-Path (Join-Path $runtimeRoot "tools\python311\python.exe"))) {
    throw "Runtime source is missing tools\python311\python.exe: $runtimeRoot"
}
if (-not (Test-Path (Join-Path $runtimeRoot "tools\models\faster-whisper-small\model.bin"))) {
    throw "Runtime source is missing the bundled Whisper model: $runtimeRoot"
}

New-Item -ItemType Directory -Force -Path $outputRootFull | Out-Null
if (Test-Path $stageRoot) {
    Remove-Item -LiteralPath $stageRoot -Recurse -Force
}
New-Item -ItemType Directory -Path $stageRoot | Out-Null

$sourceFiles = @(
    "server.py",
    "pipeline.py",
    "tongji.py",
    "vision.py",
    "transcribe_local.py",
    "whisper_api.py",
    "materials.py",
    "multiuser.py",
    "l2h.py",
    "launcher.pyw",
    "requirements.txt",
    "CHANGELOG.md",
    "start.bat",
    "start-whisper-api.bat",
    "config.example.json",
    "使用说明.txt"
)
foreach ($relativePath in $sourceFiles) {
    $sourcePath = Join-Path $repoRoot $relativePath
    if (-not (Test-Path $sourcePath)) {
        throw "Missing release source file: $relativePath"
    }
    Copy-Item -LiteralPath $sourcePath -Destination $stageRoot -Force
}

foreach ($relativeDir in @("web", "runtime", "tools")) {
    $sourceDir = if ($relativeDir -eq "web") {
        Join-Path $repoRoot $relativeDir
    } else {
        Join-Path $runtimeRoot $relativeDir
    }
    $targetDir = Join-Path $stageRoot $relativeDir
    New-Item -ItemType Directory -Path $targetDir | Out-Null
    & robocopy $sourceDir $targetDir /E /XD __pycache__ /XF *.pyc *.pyo /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "robocopy failed for $relativeDir with exit code $LASTEXITCODE"
    }
}

$config = Get-Content -Raw (Join-Path $repoRoot "config.example.json") |
    ConvertFrom-Json
$config.llm.provider = "OpenAI 兼容"
$config.llm.base_url = ""
$config.llm.api_key = ""
$config.llm.model = ""
$config.asr.cloud.base_url = ""
$config.asr.cloud.api_key = ""
$config.asr.cloud.model = ""
$config.asr.local.model = "tools/models/faster-whisper-small"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText(
    (Join-Path $stageRoot "config.json"),
    ($config | ConvertTo-Json -Depth 10),
    $utf8NoBom
)

Copy-Item -LiteralPath (Join-Path $PSScriptRoot "START-HERE.txt") -Destination $stageRoot -Force

$buildTime = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
[System.IO.File]::WriteAllText(
    (Join-Path $stageRoot "VERSION.txt"),
    @"
济济一讲 本地整合包
版本: $Version
构建时间: $buildTime
默认 API 地址: 未配置
默认模型: 未配置
默认 API Key: 未配置
"@,
    $utf8NoBom
)

$stageBytes = (Get-ChildItem -LiteralPath $stageRoot -Recurse -File |
    Measure-Object -Property Length -Sum).Sum
Write-Output ("Staged {0:N2} GB at {1}" -f ($stageBytes / 1GB), $stageRoot)

if ($SkipArchive) {
    return
}

if (Test-Path $zipPath) {
    Remove-Item -LiteralPath $zipPath -Force
}
$python = Join-Path $runtimeRoot "runtime\python.exe"
& $python (Join-Path $PSScriptRoot "make_zip.py") $stageRoot $zipPath
if ($LASTEXITCODE -ne 0) {
    throw "ZIP creation or integrity test failed with exit code $LASTEXITCODE"
}

$hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash
"$hash  $([System.IO.Path]::GetFileName($zipPath))" |
    Set-Content -LiteralPath "$zipPath.sha256.txt" -Encoding ASCII

Write-Output "Archive: $zipPath"
Write-Output "SHA-256: $hash"
