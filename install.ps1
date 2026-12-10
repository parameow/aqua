# aqua installer for Windows.
#
# Run in PowerShell:
#   irm https://raw.githubusercontent.com/parameow/aqua/claude/aqua-agent-v1/install.ps1 | iex
#
# It installs Python if needed, downloads aqua to %USERPROFILE%\aqua, sets it up,
# asks for your Anthropic API key, and adds the `aqua` command to your PATH.
# Run it again any time to update aqua.

function Install-Aqua {
    # Not "Stop": in Windows PowerShell 5.1 that turns harmless stderr output from
    # python/pip into fatal errors. Cmdlets that must succeed use -ErrorAction Stop.
    $ErrorActionPreference = "Continue"
    $ProgressPreference = "SilentlyContinue"   # makes downloads much faster
    $Branch = "claude/aqua-agent-v1"
    $Root = Join-Path $env:USERPROFILE "aqua"
    $App = Join-Path $Root "app"
    $Venv = Join-Path $Root "venv"
    $Bin = Join-Path $Root "bin"

    function Say($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
    function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red }

    # Returns the path of a Python 3.10+ interpreter, or $null.
    function Find-Python {
        $candidates = @(
            @{ Cmd = "py"; Args = @("-3") },
            @{ Cmd = "python"; Args = @() },
            @{ Cmd = "python3"; Args = @() }
        )
        foreach ($c in $candidates) {
            $found = Get-Command $c.Cmd -ErrorAction SilentlyContinue
            if (-not $found) { continue }
            # Skip the Microsoft Store placeholder that only opens the Store.
            if ($found.Source -like "*\WindowsApps\*") { continue }
            $cmdArgs = $c.Args
            try {
                $out = @(& $c.Cmd @cmdArgs -c "import sys; print(sys.version_info >= (3, 10)); print(sys.executable)" 2>$null)
            } catch { continue }
            if ($LASTEXITCODE -eq 0 -and $out.Count -ge 2 -and $out[0] -eq "True") { return $out[1] }
        }
        foreach ($v in @("313", "312", "311", "310")) {
            $p = Join-Path $env:LOCALAPPDATA "Programs\Python\Python$v\python.exe"
            if (Test-Path $p) { return $p }
        }
        return $null
    }

    Write-Host ""
    Write-Host "Installing aqua" -ForegroundColor Cyan
    Write-Host ""

    # 1. Python
    $Python = Find-Python
    if (-not $Python) {
        Say "Python 3.10+ not found. Installing Python 3.12 (this can take a few minutes)..."
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Fail "winget isn't available, so Python can't be installed automatically."
            Write-Host "Install Python from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'),"
            Write-Host "then run this installer again."
            return
        }
        winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
        $Python = Find-Python
        if (-not $Python) {
            Fail "Python was installed but couldn't be found. Close this window, open a new PowerShell and run the installer again."
            return
        }
    }
    Say "Using Python: $Python"

    # 2. Download aqua
    Say "Downloading aqua..."
    $zip = Join-Path $env:TEMP "aqua-download.zip"
    $unzip = Join-Path $env:TEMP "aqua-download"
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/parameow/aqua/archive/refs/heads/$Branch.zip" -OutFile $zip -ErrorAction Stop
        if (Test-Path $unzip) { Remove-Item $unzip -Recurse -Force -ErrorAction Stop }
        Expand-Archive -Path $zip -DestinationPath $unzip -Force -ErrorAction Stop
        $src = Get-ChildItem $unzip -Directory | Select-Object -First 1
        New-Item -ItemType Directory -Force -Path $Root -ErrorAction Stop | Out-Null
        if (Test-Path $App) { Remove-Item $App -Recurse -Force -ErrorAction Stop }
        Move-Item $src.FullName $App -ErrorAction Stop
    } catch {
        Fail "Downloading aqua failed: $($_.Exception.Message)"
        Write-Host "If aqua is running in another window, close it and run the installer again."
        return
    }
    Remove-Item $zip, $unzip -Recurse -Force -ErrorAction SilentlyContinue

    # 3. Install into its own Python environment
    $VenvPython = Join-Path $Venv "Scripts\python.exe"
    if (-not (Test-Path $VenvPython)) {
        Say "Creating a Python environment for aqua..."
        & $Python -m venv $Venv
        if ($LASTEXITCODE -ne 0) { Fail "Couldn't create the Python environment."; return }
    }
    Say "Installing aqua and its dependencies..."
    & $VenvPython -m pip install --quiet --disable-pip-version-check $App
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed (see the messages above)."; return }
    & $VenvPython -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps $App
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed (see the messages above)."; return }

    # 4. The `aqua` command
    New-Item -ItemType Directory -Force -Path $Bin | Out-Null
    $exe = Join-Path $Venv "Scripts\aqua.exe"
    Set-Content -Path (Join-Path $Bin "aqua.cmd") -Value "@echo off`r`n`"$exe`" %*" -Encoding ASCII
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) { $userPath = "" }
    if (($userPath -split ";") -notcontains $Bin) {
        $newPath = if ($userPath) { "$userPath;$Bin" } else { $Bin }
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    }
    if (($env:Path -split ";") -notcontains $Bin) { $env:Path = "$env:Path;$Bin" }

    # 5. API key
    $existing = $env:ANTHROPIC_API_KEY
    if (-not $existing) { $existing = [Environment]::GetEnvironmentVariable("ANTHROPIC_API_KEY", "User") }
    if ($existing) {
        $env:ANTHROPIC_API_KEY = $existing
        Say "Found your Anthropic API key."
    } else {
        Write-Host ""
        Write-Host "aqua needs an Anthropic API key. Create one at https://platform.claude.com (API keys)."
        Write-Host "The key is saved to your Windows user account so you only enter it once."
        $secure = Read-Host "Paste your API key (it starts with sk-ant-) and press Enter" -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
        $key = "$key".Trim()
        if ($key) {
            [Environment]::SetEnvironmentVariable("ANTHROPIC_API_KEY", $key, "User")
            $env:ANTHROPIC_API_KEY = $key
            Say "API key saved."
        } else {
            Write-Host "No key entered. You can run the installer again later to add one." -ForegroundColor Yellow
        }
    }

    Write-Host ""
    Write-Host "aqua is installed." -ForegroundColor Green
    Write-Host "Type  aqua  and press Enter to start. (In other windows that were already open, restart them first.)"
    Write-Host ""
}

Install-Aqua
