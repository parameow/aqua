# Puts together the files the Windows installer ships, in installer\build\Skein:
#   python\   Python from python.org (its "nuget" package: a complete Python with pip and venv
#             that installs nothing system-wide), with a .pth file that adds lib\ to its path
#   lib\      Skein and its one dependency (anthropic), with build.json saying which version
#   bin\      skein.cmd, the `skein` command
#   skein.ico
# Then build the installer with:  iscc /DAppVersion=<version> installer\skein.iss
#
#   installer\build.ps1 -Version 0.1.0.42 [-Commit <sha>]
param(
    [Parameter(Mandatory = $true)] [string] $Version,
    [string] $Commit = "",
    [string] $Repo = "parameow/skein"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# Python 3.14: PyTorch has wheels for it, which `skein model train` needs.
$PythonVersion = "3.14.11"
$PythonSha256 = "8a4fa1ea5416120d30b6488ac4757cd0ccca3f132e3b7da22d696ccad30090ae"

$Repo_ = Split-Path -Parent $PSScriptRoot
$Work = Join-Path $PSScriptRoot "build"
$Out = Join-Path $Work "Skein"
$Py = Join-Path $Out "python\python.exe"

function Write-Utf8($path, $text) {
    [IO.File]::WriteAllText($path, $text, (New-Object Text.UTF8Encoding $false))
}
function Assert-Ok($what) {
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)" }
}

if ($Version -notmatch '^\d+(\.\d+){1,3}$') { throw "Version must look like 0.1.0.42, not '$Version'" }
if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Out | Out-Null

# 1. Python
$zip = Join-Path $Work "python-$PythonVersion.zip"
if (-not (Test-Path $zip) -or (Get-FileHash $zip -Algorithm SHA256).Hash -ne $PythonSha256) {
    Write-Host "Downloading Python $PythonVersion"
    Invoke-WebRequest -UseBasicParsing -Uri "https://api.nuget.org/v3-flatcontainer/python/$PythonVersion/python.$PythonVersion.nupkg" -OutFile $zip
}
$hash = (Get-FileHash $zip -Algorithm SHA256).Hash
if ($hash -ne $PythonSha256) { throw "Python $PythonVersion has SHA-256 $hash, expected $PythonSha256" }
$unzip = Join-Path $Work "python-$PythonVersion"
if (Test-Path $unzip) { Remove-Item $unzip -Recurse -Force }
Expand-Archive -Path $zip -DestinationPath $unzip
Move-Item (Join-Path $unzip "tools") (Join-Path $Out "python")
Remove-Item $unzip -Recurse -Force
$sig = Get-AuthenticodeSignature $Py
if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notlike "*Python Software Foundation*") {
    throw "python.exe isn't signed by the Python Software Foundation ($($sig.Status))"
}

# 2. Skein and anthropic, into lib\ (replaced whole on every update)
$Lib = Join-Path $Out "lib"
Write-Host "Installing Skein into $Lib"
& $Py -I -m pip install --disable-pip-version-check --no-cache-dir --no-warn-script-location --target $Lib $Repo_
Assert-Ok "pip install"
foreach ($extra in @("bin", "Scripts")) {
    $p = Join-Path $Lib $extra
    if (Test-Path $p) { Remove-Item $p -Recurse -Force }
}
Write-Utf8 (Join-Path $Lib "skein\build.json") ((@{ version = $Version; repo = $Repo; commit = $Commit } | ConvertTo-Json) + "`n")
# Python reads .pth files in site-packages at startup: this one adds lib\ to its path.
Write-Utf8 (Join-Path $Out "python\Lib\site-packages\skein-app.pth") "..\..\..\lib`n"
# Compile ahead, so the first start after each update is quick (a file that won't compile is fine).
& $Py -I -m compileall -q -j 0 $Lib | Out-Null
$global:LASTEXITCODE = 0

# 3. The skein command, and the icon
New-Item -ItemType Directory -Force -Path (Join-Path $Out "bin") | Out-Null
# -I: ignore PYTHON* variables and the current folder, so another Python's settings can't break it.
Set-Content -Path (Join-Path $Out "bin\skein.cmd") -Encoding Ascii -Value "@echo off`r`n`"%~dp0..\python\python.exe`" -I -m skein %*"
Copy-Item (Join-Path $Repo_ "skein\web\static\skein.ico") (Join-Path $Out "skein.ico")

# 4. Does it run?
$said = & (Join-Path $Out "bin\skein.cmd") --version
Assert-Ok "skein --version"
if ("$said".Trim() -ne "Skein $Version") { throw "skein --version said '$said', expected 'Skein $Version'" }
$size = (Get-ChildItem $Out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("Built Skein {0} in {1} ({2:N0} MB)" -f $Version, $Out, $size)
