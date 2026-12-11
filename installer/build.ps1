# Puts together the files the Windows installer ships, in installer\build\Skein:
#   Skein.exe the app (installer\app\Skein.cs): opens Skein in a window of its own with WebView2,
#             the browser engine built into Windows, whose DLLs from Microsoft go next to it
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
# Microsoft's WebView2 SDK, for Skein.exe's window. (The browser engine itself comes with Windows.)
$WebView2Version = "1.0.4370.26"
$WebView2Sha256 = "1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4"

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
# Downloads a NuGet package (once), checks its SHA-256 and unpacks it into a fresh folder.
function Get-Package($name, $version, $sha256) {
    $zip = Join-Path $Work "$name-$version.zip"
    if (-not (Test-Path $zip) -or (Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha256) {
        Write-Host "Downloading $name $version"
        Invoke-WebRequest -UseBasicParsing -Uri "https://api.nuget.org/v3-flatcontainer/$name/$version/$name.$version.nupkg" -OutFile $zip
    }
    $hash = (Get-FileHash $zip -Algorithm SHA256).Hash
    if ($hash -ne $sha256) { throw "$name $version has SHA-256 $hash, expected $sha256" }
    $dir = Join-Path $Work "$name-$version"
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
    Expand-Archive -Path $zip -DestinationPath $dir
    return $dir
}
function Assert-Signed($file, $by) {
    $sig = Get-AuthenticodeSignature $file
    if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notlike "*$by*") {
        throw "$(Split-Path -Leaf $file) isn't signed by $by ($($sig.Status))"
    }
}

if ($Version -notmatch '^\d+(\.\d+){1,3}$') { throw "Version must look like 0.1.0.42, not '$Version'" }
if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Out | Out-Null

# 1. Python
$unzip = Get-Package "python" $PythonVersion $PythonSha256
Move-Item (Join-Path $unzip "tools") (Join-Path $Out "python")
Remove-Item $unzip -Recurse -Force
Assert-Signed $Py "Python Software Foundation"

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

# 4. Skein.exe, built with the C# compiler that comes with Windows (.NET Framework 4)
$unzip = Get-Package "microsoft.web.webview2" $WebView2Version $WebView2Sha256
foreach ($dll in @("lib\net462\Microsoft.Web.WebView2.Core.dll", "lib\net462\Microsoft.Web.WebView2.WinForms.dll",
                   "runtimes\win-x64\native\WebView2Loader.dll")) {
    Assert-Signed (Join-Path $unzip $dll) "Microsoft Corporation"
    Copy-Item (Join-Path $unzip $dll) $Out
}
Copy-Item (Join-Path $unzip "LICENSE.txt") (Join-Path $Out "WebView2-LICENSE.txt")
Remove-Item $unzip -Recurse -Force
# What Task Manager and the file's Properties say.
$info = Join-Path $Work "AssemblyInfo.cs"
Write-Utf8 $info (@(
    "[assembly: System.Reflection.AssemblyTitle(`"Skein`")]",
    "[assembly: System.Reflection.AssemblyProduct(`"Skein`")]",
    "[assembly: System.Reflection.AssemblyVersion(`"$Version`")]",
    "[assembly: System.Reflection.AssemblyFileVersion(`"$Version`")]") -join "`r`n")
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$src = Join-Path $PSScriptRoot "app"
& $csc /nologo /target:winexe /platform:x64 /optimize+ /warnaserror+ "/out:$(Join-Path $Out 'Skein.exe')" `
    "/win32icon:$(Join-Path $Out 'skein.ico')" "/win32manifest:$(Join-Path $src 'Skein.manifest')" `
    "/r:$(Join-Path $Out 'Microsoft.Web.WebView2.Core.dll')" "/r:$(Join-Path $Out 'Microsoft.Web.WebView2.WinForms.dll')" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll (Join-Path $src "Skein.cs") $info
Assert-Ok "Building Skein.exe"

# 5. Does it run?
$said = & (Join-Path $Out "bin\skein.cmd") --version
Assert-Ok "skein --version"
if ("$said".Trim() -ne "Skein $Version") { throw "skein --version said '$said', expected 'Skein $Version'" }
$size = (Get-ChildItem $Out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("Built Skein {0} in {1} ({2:N0} MB)" -f $Version, $Out, $size)
