# Tries the built installer for real on a GitHub runner:
#   1. install it silently, and check the files, shortcuts, PATH and the private Python
#   2. `skein model check`, and setting up the training environment from the private Python
#   3. open Skein, then update it the way the app does ("restart to install"): it downloads the
#      installer, checks its SHA-256, closes Skein, installs and opens Skein again
#   4. uninstall, and check ~/.skein was left alone
# It installs into %LOCALAPPDATA%\Programs\Skein and changes your PATH, so it only runs on CI.
#
#   installer\smoke-test.ps1 -Installer installer\output\SkeinSetup-0.1.0.42.exe -Version 0.1.0.42 [-Full]
# -Full sets up the real training environment (PyTorch and friends, about 1 GB); without it the
# same steps install a small package instead.
param(
    [Parameter(Mandatory = $true)] [string] $Installer,
    [Parameter(Mandatory = $true)] [string] $Version,
    [switch] $Full
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
if (-not $env:GITHUB_ACTIONS) { throw "This test installs and uninstalls Skein for real. It's meant for GitHub's machines." }

$Installer = (Resolve-Path $Installer).Path
$App = Join-Path $env:LOCALAPPDATA "Programs\Skein"
$Py = Join-Path $App "python\python.exe"
$Data = Join-Path $env:USERPROFILE ".skein"
$Logs = Join-Path $env:RUNNER_TEMP "skein-logs"
$Port = 8642
New-Item -ItemType Directory -Force -Path $Logs, $Data | Out-Null
trap {  # on failure, keep what the app window printed with the installer's logs
    Copy-Item (Join-Path $Data "ui.log") $Logs -ErrorAction SilentlyContinue
    break
}

function Step($m) { Write-Host "`n== $m" -ForegroundColor Cyan }
function Check($ok, $m) { if (-not $ok) { throw "FAILED: $m" }; Write-Host "ok  $m" }
function Get-UserPath { "$([Environment]::GetEnvironmentVariable('Path', 'User'))" }
function Get-Entries($path) { @("$path" -split ";" | Where-Object { $_ }) }
function Get-SkeinProcesses {
    @(Get-CimInstance Win32_Process | Where-Object {
        $_.ExecutablePath -and $_.ExecutablePath.StartsWith("$App\", [StringComparison]::OrdinalIgnoreCase) })
}
function Wait-For([scriptblock] $ok, [int] $seconds, $what) {
    $end = (Get-Date).AddSeconds($seconds)
    while (-not (& $ok)) {
        if ((Get-Date) -gt $end) { throw "Timed out after $seconds s waiting for: $what" }
        Start-Sleep -Milliseconds 500
    }
}
function Invoke-Setup([string] $exe, [string[]] $more) {
    (Start-Process -FilePath $exe -ArgumentList $more -Wait -PassThru).ExitCode
}
# Runs Python code with the installed Python (from a file: no quoting trouble).
function Invoke-Py([string] $code) {
    $file = Join-Path $env:RUNNER_TEMP "skein-check.py"
    [IO.File]::WriteAllText($file, $code)
    $ErrorActionPreference = "Continue"
    $out = & $Py -I $file 2>&1 | ForEach-Object { "$_" }
    $code_ = $LASTEXITCODE
    $out | ForEach-Object { Write-Host "    $_" }
    if ($code_ -ne 0) { throw "Python check failed (exit code $code_)" }
    return $out
}
function Get-Token { (Get-Content (Join-Path $Data "ui-token") -Raw).Trim() }
function Invoke-Ui([string] $path, $body = $null) {
    $h = @{ "X-Skein-Token" = (Get-Token) }
    $uri = "http://127.0.0.1:$Port$path"
    if ($null -eq $body) { return Invoke-RestMethod -Uri $uri -Headers $h -TimeoutSec 5 }
    return Invoke-RestMethod -Uri $uri -Headers $h -Method Post -ContentType "application/json" -Body ($body | ConvertTo-Json) -TimeoutSec 10
}
function Test-UiUp {
    try { return [bool](Invoke-Ui "/api/ping").ok } catch { return $false }
}

# -- 1. install --------------------------------------------------------------------------------
Step "Install"
Set-Content -Path (Join-Path $Data "smoke-marker.txt") -Value "Skein's installer must never touch this folder."
$pathBefore = Get-UserPath
$code = Invoke-Setup $Installer @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/LOG=$Logs\install.log")
Check ($code -eq 0) "the installer finished (exit code $code)"
foreach ($f in @("python\python.exe", "python\pythonw.exe", "python\Lib\venv\scripts\nt\venvlauncher.exe",
                 "python\Lib\site-packages\skein-app.pth", "lib\skein\build.json", "lib\skein\launch.py",
                 "lib\anthropic\__init__.py", "bin\skein.cmd", "skein.ico", "unins000.exe")) {
    Check (Test-Path (Join-Path $App $f)) "installed $f"
}
$build = Get-Content (Join-Path $App "lib\skein\build.json") -Raw | ConvertFrom-Json
Check ($build.version -eq $Version) "build.json says version $($build.version)"

$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath("Programs", "DoNotVerify"), [Environment]::GetFolderPath("Desktop", "DoNotVerify"))
foreach ($dir in $places) {
    $lnk = Join-Path $dir "Skein.lnk"
    Check (Test-Path $lnk) "shortcut $lnk"
    $s = $shell.CreateShortcut($lnk)
    Check ($s.TargetPath -ieq (Join-Path $App "python\pythonw.exe")) "it starts pythonw.exe, which has no console window"
    Check ($s.Arguments -eq "-I -m skein.launch") "it runs skein.launch"
    Check ($s.IconLocation -like "*skein.ico*") "it has Skein's icon"
}
$entries = Get-Entries (Get-UserPath)
Check ($entries[0] -ieq "$App\bin") "PATH starts with $App\bin"

$said = & (Join-Path $App "bin\skein.cmd") --version
Check ("$said".Trim() -eq "Skein $Version") "skein --version says '$said'"
Invoke-Py @"
import json, sqlite3, ssl, sys, venv
import anthropic
from skein import updates
assert sys.prefix.lower() == r'$App\python'.lower(), sys.prefix
assert updates.installed_by_installer() and updates.current_version() == '$Version'
assert sys.version_info[:2] == (3, 14), sys.version
print('Python', sys.version.split()[0], 'at', sys.prefix, '| anthropic', anthropic.__version__, '|', ssl.OPENSSL_VERSION)
"@ | Out-Null

# -- 2. your own model ---------------------------------------------------------------------------
Step "skein model check"
$ErrorActionPreference = "Continue"
$out = (& (Join-Path $App "bin\skein.cmd") model check 2>&1 | ForEach-Object { "$_" }) -join "`n"
$ErrorActionPreference = "Stop"
Write-Host $out
Check ($out -match "Disk space") "it ran its checks (failing ones are expected here: no Ollama, no graphics card)"
Check ($out -notmatch "PyTorch may not support this Python") "no warning about this Python"

Step ("Training environment" + $(if ($Full) { " (full: PyTorch, transformers, peft)" } else { " (light)" }))
$env:SKEIN_SMOKE_FULL = if ($Full) { "1" } else { "" }
Invoke-Py @'
import os, subprocess, sys
from skein import own_model
from skein.config import Config

config = Config.load()
full = os.environ.get("SKEIN_SMOKE_FULL") == "1"
if not full:
    # The same steps with a small package in place of the 1 GB of PyTorch and friends.
    own_model.PACKAGES = ["six"]
    real_run = own_model._run
    skip = {"--index-url", own_model.TORCH_CPU_INDEX, own_model.TORCH_CUDA_INDEX}
    def run(cmd, say, **kw):
        return real_run(["six" if str(c) == "torch" else c for c in cmd if str(c) not in skip], say, **kw)
    own_model._run = run
    own_model.converter_dir = lambda config, say=print: None
py = own_model.setup_env(config, own_model.Hardware("cpu", "CI", 0))
assert py == own_model.env_python(config) and py.exists(), py
cfg = (own_model.env_dir(config) / "pyvenv.cfg").read_text(encoding="utf-8")
print(cfg.strip())
home = next(l.split("=", 1)[1].strip() for l in cfg.splitlines() if l.startswith("home"))
assert home.lower() == os.path.dirname(sys.executable).lower(), (home, sys.executable)
check = "import torch, transformers, peft; print('torch', torch.__version__)" if full else "import six; print('six', six.__version__)"
print(subprocess.run([str(py), "-c", check], check=True, capture_output=True, text=True).stdout.strip())
'@ | Out-Null

# -- 3. update while Skein is open ----------------------------------------------------------------
Step "Update from the app window"
# Pretend GitHub has a newer release: this installer, served from this machine.
$feed = Join-Path $env:RUNNER_TEMP "fake-release"
New-Item -ItemType Directory -Force -Path $feed | Out-Null
$parts = $Version.Split("."); $parts[-1] = [string]([int]$parts[-1] + 1); $newer = $parts -join "."
$name = "SkeinSetup-$newer.exe"
Copy-Item $Installer (Join-Path $feed $name)
$sha = (Get-FileHash (Join-Path $feed $name) -Algorithm SHA256).Hash.ToLower()
Set-Content -Path (Join-Path $feed "$name.sha256") -Value "$sha  $name" -Encoding Ascii
$base = "http://127.0.0.1:8765"
@{ tag_name = "v$newer"; html_url = "$base/"; assets = @(
    @{ name = $name; browser_download_url = "$base/$name"; size = (Get-Item (Join-Path $feed $name)).Length },
    @{ name = "$name.sha256"; browser_download_url = "$base/$name.sha256"; size = 100 }) } |
    ConvertTo-Json -Depth 5 | Set-Content -Path (Join-Path $feed "latest.json") -Encoding Ascii
# Served by GitHub's Python, not Skein's: the installer closes everything that runs from Skein's folder.
$serverPy = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $serverPy) { $serverPy = $Py }
$server = Start-Process -FilePath $serverPy -ArgumentList @("-I", "-m", "http.server", "8765", "--bind", "127.0.0.1", "--directory", $feed) -PassThru -WindowStyle Hidden
$env:SKEIN_UPDATE_URL = "$base/latest.json"
try {
    Start-Process -FilePath (Join-Path $App "python\pythonw.exe") -ArgumentList "-I -m skein.launch --no-browser" -WorkingDirectory $env:USERPROFILE
    Wait-For { Test-UiUp } 90 "the app window's server to start"
    $before = Get-SkeinProcesses | Where-Object { $_.ProcessId -ne $server.Id }
    Check ($before.Count -ge 1) "Skein is running from $App (pids $($before.ProcessId -join ', '))"
    Check (-not ($before | Where-Object { $_.Name -ieq "pythonw.exe" })) "the launcher has gone; python.exe runs in a console with no window"
    Wait-For { (Invoke-Ui "/api/update").available } 60 "the app to see the newer release"
    $state = Invoke-Ui "/api/update"
    Check ($state.installer -and $state.latest -eq $newer -and $state.current -eq $Version) "the app offers $newer (it has $($state.current))"
    $state = Invoke-Ui "/api/update/install" @{}
    Check ($state.status -in @("downloading", "installing")) "restart to install: $($state.status)"
    Wait-For { -not (Test-UiUp) } 120 "Skein to close for the update"
    foreach ($p in $before) {
        Wait-For { -not (Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue) } 60 "pid $($p.ProcessId) to end"
    }
    Write-Host "ok  Skein closed"
    Wait-For { Test-UiUp } 180 "Skein to open again after the update"
    $after = Get-SkeinProcesses | Where-Object { $_.ProcessId -ne $server.Id }
    Check ($after.Count -ge 1 -and -not ($after.ProcessId | Where-Object { $before.ProcessId -contains $_ })) "Skein opened again (pids $($after.ProcessId -join ', '))"
    Check ((Invoke-Ui "/api/update").current -eq $Version) "and runs the installed version"
    $updateLog = Join-Path ([IO.Path]::GetTempPath()) "skein-update.log"
    Check (Test-Path $updateLog) "the update wrote its log"
    Copy-Item $updateLog $Logs
    Check ((Get-Content $updateLog -Raw) -match "Closing Skein") "the installer closed Skein first"
} finally {
    Remove-Item Env:\SKEIN_UPDATE_URL -ErrorAction SilentlyContinue
    Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
}

# -- 4. uninstall ---------------------------------------------------------------------------------
Step "Uninstall (with Skein open)"
Check (Test-UiUp) "Skein is open"
Start-Process -FilePath (Join-Path $App "unins000.exe") -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$Logs\uninstall.log") -Wait
# The uninstaller carries on from a copy of itself in the temp folder.
Wait-For { -not (Test-Path (Join-Path $App "unins000.exe")) } 180 "the uninstaller to finish"
Wait-For { -not (Test-Path $App) } 60 "$App to be removed"
Check (-not (Test-UiUp)) "Skein was closed"
Check ((Get-SkeinProcesses).Count -eq 0) "nothing runs from the install folder"
foreach ($dir in $places) {
    Check (-not (Test-Path (Join-Path $dir "Skein.lnk"))) "shortcut removed from $dir"
}
Check (-not ((Get-Entries (Get-UserPath)) -contains "$App\bin")) "PATH no longer has $App\bin"
Check (((Get-Entries (Get-UserPath)) -join ";") -eq ((Get-Entries $pathBefore) -join ";")) "the rest of PATH is as it was"
Check (Test-Path (Join-Path $Data "smoke-marker.txt")) "~/.skein is still there"
Check (Test-Path (Join-Path $Data "training\env\pyvenv.cfg")) "so is the training environment in it"
Check (Test-Path (Join-Path $Data "ui-token")) "and the app's own files"
Write-Host "`nAll good." -ForegroundColor Green
exit 0
