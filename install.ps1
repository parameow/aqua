# Skein installer for Windows.
#
# Run in PowerShell:
#   irm https://raw.githubusercontent.com/parameow/aqua/claude/aqua-agent-v1/install.ps1 | iex
#
# It installs Python if needed, downloads Skein to %USERPROFILE%\skein, sets it up and
# adds the `skein` command to your PATH. Then it sets up the model: by default a free
# local one through Ollama (installed and downloaded for you), or Claude with an API key.
# Run it again any time to update Skein.

function Install-Skein {
    # Not "Stop": in Windows PowerShell 5.1 that turns harmless stderr output from
    # python/pip into fatal errors. Cmdlets that must succeed use -ErrorAction Stop.
    $ErrorActionPreference = "Continue"
    $ProgressPreference = "SilentlyContinue"   # makes downloads much faster
    $Branch = "claude/aqua-agent-v1"
    $Root = Join-Path $env:USERPROFILE "skein"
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

    # Writes provider (and optionally ollama_model) into %USERPROFILE%\.skein\config.json.
    function Stop-Skein {
        # Every Skein process runs from (or is started with) a file inside $Venv.
        $mine = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $_.ProcessId -ne $PID -and (
                ("$($_.ExecutablePath)" -like "$Venv\*") -or ("$($_.CommandLine)" -like "*$Venv\*"))
        })
        if ($mine.Count -eq 0) { return }
        Say "Closing Skein so it can be updated..."
        foreach ($p in $mine) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Seconds 2
    }

    function Set-SkeinProvider($provider, $ollamaModel) {
        $skeinHome = if ($env:SKEIN_HOME) { $env:SKEIN_HOME } elseif ($env:AQUA_HOME) { $env:AQUA_HOME } else { Join-Path $env:USERPROFILE ".skein" }
        New-Item -ItemType Directory -Force -Path $skeinHome | Out-Null
        $cfgPath = Join-Path $skeinHome "config.json"
        $cfg = [pscustomobject]@{}
        if (Test-Path $cfgPath) {
            try { $cfg = Get-Content $cfgPath -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop } catch { $cfg = [pscustomobject]@{} }
            if (-not $cfg) { $cfg = [pscustomobject]@{} }
        }
        $cfg | Add-Member -NotePropertyName provider -NotePropertyValue $provider -Force
        if ($ollamaModel) { $cfg | Add-Member -NotePropertyName ollama_model -NotePropertyValue $ollamaModel -Force }
        $json = $cfg | ConvertTo-Json
        [IO.File]::WriteAllText($cfgPath, $json, (New-Object Text.UTF8Encoding $false))
    }

    # Skein used to be called aqua. Close the old version, remove its program files and
    # shortcuts, and move your memory, skills and chats from .aqua to .skein.
    function Move-FromAqua {
        $OldRoot = Join-Path $env:USERPROFILE "aqua"
        $OldVenv = Join-Path $OldRoot "venv"
        $OldData = Join-Path $env:USERPROFILE ".aqua"
        $NewData = Join-Path $env:USERPROFILE ".skein"
        if (-not (Test-Path $OldRoot) -and -not (Test-Path $OldData)) { return }
        Say "Moving over from aqua (Skein's old name)..."
        $old = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $_.ProcessId -ne $PID -and (
                ("$($_.ExecutablePath)" -like "$OldVenv\*") -or ("$($_.CommandLine)" -like "*$OldVenv\*"))
        })
        foreach ($p in $old) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
        if ($old.Count -gt 0) { Start-Sleep -Seconds 2 }

        if ((Test-Path $OldData) -and -not (Test-Path $NewData) -and -not $env:SKEIN_HOME -and -not $env:AQUA_HOME) {
            try {
                Move-Item $OldData $NewData -ErrorAction Stop
                Say "Your memory, skills and chats are now in $NewData"
            } catch {
                Write-Host "Couldn't move $OldData yet; Skein will move it the first time it starts." -ForegroundColor Yellow
            }
        }

        foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
            if ($dir) { Remove-Item (Join-Path $dir "aqua.lnk") -Force -ErrorAction SilentlyContinue }
        }
        $OldBin = Join-Path $OldRoot "bin"
        $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
        if ($userPath -and (($userPath -split ";") -contains $OldBin)) {
            $kept = ($userPath -split ";" | Where-Object { $_ -and $_ -ne $OldBin }) -join ";"
            [Environment]::SetEnvironmentVariable("Path", $kept, "User")
        }
        $env:Path = ($env:Path -split ";" | Where-Object { $_ -and $_ -ne $OldBin }) -join ";"
        # Only the parts the old installer made; anything else you put there stays.
        foreach ($name in @("app", "venv", "bin", "aqua.ico")) {
            $item = Join-Path $OldRoot $name
            if (Test-Path $item) { Remove-Item $item -Recurse -Force -ErrorAction SilentlyContinue }
        }
        if ((Test-Path $OldRoot) -and -not (Get-ChildItem $OldRoot -Force -ErrorAction SilentlyContinue)) {
            Remove-Item $OldRoot -Force -ErrorAction SilentlyContinue
        }
    }

    function Find-Ollama {
        $cmd = Get-Command ollama -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
        $p = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path $p) { return $p }
        return $null
    }

    function Test-OllamaUp {
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/version" -TimeoutSec 3 -ErrorAction Stop | Out-Null
            return $true
        } catch { return $false }
    }

    # Installs Ollama if needed, starts it, and downloads a model. Returns $true on success.
    function Setup-Ollama {
        $ollama = Find-Ollama
        if (-not $ollama) {
            Say "Installing Ollama..."
            if (Get-Command winget -ErrorAction SilentlyContinue) {
                winget install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements | Out-Host
            } else {
                $setup = Join-Path $env:TEMP "OllamaSetup.exe"
                try {
                    Invoke-WebRequest -UseBasicParsing -Uri "https://ollama.com/download/OllamaSetup.exe" -OutFile $setup -ErrorAction Stop
                } catch {
                    Fail "Couldn't download Ollama: $($_.Exception.Message)"
                    Write-Host "Install it from https://ollama.com/download, then run this installer again."
                    return $false
                }
                Write-Host "The Ollama setup window will open. Click through it, then come back here."
                Start-Process -FilePath $setup -Wait
            }
            $ollama = Find-Ollama
            if (-not $ollama) {
                Fail "Ollama didn't install. Install it from https://ollama.com/download, then run this installer again."
                return $false
            }
        }
        Say "Using Ollama: $ollama"

        if (-not (Test-OllamaUp)) {
            Say "Starting Ollama..."
            Start-Process -FilePath $ollama -ArgumentList "serve" -WindowStyle Hidden
            for ($i = 0; $i -lt 30 -and -not (Test-OllamaUp); $i++) { Start-Sleep -Seconds 1 }
            if (-not (Test-OllamaUp)) {
                Fail "Ollama didn't start. Open the Ollama app from the Start menu, then run this installer again."
                return $false
            }
        }

        # Pick a model that fits this PC's memory.
        $ramGB = 0
        try { $ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem -ErrorAction Stop).TotalPhysicalMemory / 1GB) } catch {}
        $model = if ($ramGB -gt 0 -and $ramGB -lt 12) { "qwen3:4b" } else { "qwen3:8b" }
        if ($ramGB -gt 0) { Say "This PC has about $ramGB GB of memory, so Skein will use $model." }
        Say "Downloading $model (a few GB; this is the slow part)..."
        & $ollama pull $model | Out-Host
        if ($LASTEXITCODE -ne 0) {
            Fail "Downloading the model failed. Check your internet connection and run this installer again."
            return $false
        }
        Set-SkeinProvider "ollama" $model
        Say "skein is set to use $model through Ollama."
        return $true
    }

    function Setup-ApiKey {
        $existing = $env:ANTHROPIC_API_KEY
        if (-not $existing) { $existing = [Environment]::GetEnvironmentVariable("ANTHROPIC_API_KEY", "User") }
        if ($existing) {
            $env:ANTHROPIC_API_KEY = $existing
            Say "Found your Anthropic API key."
            return
        }
        Write-Host ""
        Write-Host "skein needs an Anthropic API key. Create one at https://platform.claude.com (API keys)."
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
    Write-Host "Installing Skein" -ForegroundColor Cyan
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

    # 2. Close any Skein that is still running: Windows can't replace a program while it runs
    Stop-Skein
    Move-FromAqua

    Say "Downloading Skein..."
    $zip = Join-Path $env:TEMP "skein-download.zip"
    $unzip = Join-Path $env:TEMP "skein-download"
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
        Fail "Downloading Skein failed: $($_.Exception.Message)"
        Write-Host "If Skein is running in another window, close it and run the installer again."
        return
    }
    Remove-Item $zip, $unzip -Recurse -Force -ErrorAction SilentlyContinue

    # 3. Install into its own Python environment
    $VenvPython = Join-Path $Venv "Scripts\python.exe"
    if (-not (Test-Path $VenvPython)) {
        Say "Creating a Python environment for Skein..."
        & $Python -m venv $Venv
        if ($LASTEXITCODE -ne 0) { Fail "Couldn't create the Python environment."; return }
    }
    Say "Installing Skein and its dependencies..."
    & $VenvPython -m pip install --quiet --disable-pip-version-check $App
    if ($LASTEXITCODE -ne 0) {
        # Usually a file still in use; close Skein again and retry once.
        Stop-Skein
        & $VenvPython -m pip install --quiet --disable-pip-version-check $App
    }
    if ($LASTEXITCODE -ne 0) {
        Fail "pip install failed (see the messages above)."
        Write-Host "Close every Skein window, then run the installer again."
        return
    }
    & $VenvPython -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps $App
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed (see the messages above)."; return }

    # 4. The `skein` command
    New-Item -ItemType Directory -Force -Path $Bin | Out-Null
    # Relative path, so the file stays plain ASCII whatever the user's folder is called.
    Set-Content -Path (Join-Path $Bin "skein.cmd") -Value "@echo off`r`n`"%~dp0..\venv\Scripts\skein.exe`" %*" -Encoding ASCII
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) { $userPath = "" }
    if (($userPath -split ";") -notcontains $Bin) {
        $newPath = if ($userPath) { "$userPath;$Bin" } else { $Bin }
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    }
    if (($env:Path -split ";") -notcontains $Bin) { $env:Path = "$env:Path;$Bin" }

    # 5. Choose how Skein thinks: a free local model (Ollama) or Claude (paid API)
    Write-Host ""
    Write-Host "How should Skein run?"
    Write-Host "  1) Free, on this PC, with Ollama (no account or API key needed)"
    Write-Host "  2) Claude, through the Anthropic API (smarter, but pay-as-you-go)"
    $choice = Read-Host "Type 1 or 2 and press Enter (just Enter = 1)"
    if ("$choice".Trim() -eq "2") {
        Set-SkeinProvider "anthropic" $null
        Setup-ApiKey
    } else {
        if (-not (Setup-Ollama)) { return }
    }

    # 6. Desktop and Start menu shortcuts that open the Skein app window
    $SkeinExe = Join-Path $Venv "Scripts\skein.exe"
    $Icon = Join-Path $Root "skein.ico"
    Copy-Item (Join-Path $App "skein\web\static\skein.ico") $Icon -Force -ErrorAction SilentlyContinue
    $made = $false
    try {
        $shell = New-Object -ComObject WScript.Shell -ErrorAction Stop
        $places = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))
        foreach ($dir in $places) {
            if (-not $dir -or -not (Test-Path $dir)) { continue }
            $lnk = $shell.CreateShortcut((Join-Path $dir "skein.lnk"))
            $lnk.TargetPath = $SkeinExe
            $lnk.Arguments = "ui"
            $lnk.WorkingDirectory = $env:USERPROFILE
            $lnk.WindowStyle = 7   # start minimized: the app opens in your browser
            $lnk.Description = "Open Skein"
            if (Test-Path $Icon) { $lnk.IconLocation = "$Icon,0" }
            $lnk.Save()
            $made = $true
        }
    } catch {
        Write-Host "Couldn't create the desktop shortcut. You can still type  skein ui  to open the app." -ForegroundColor Yellow
    }

    Write-Host ""
    Write-Host "skein is installed." -ForegroundColor Green
    if ($made) { Write-Host "Double-click  Skein  on your desktop (or find it in the Start menu) to open the app." }
    Write-Host "Or type  skein ui  for the app window, or  skein  to chat right here in the terminal."
    Write-Host "(Terminal windows that were already open need restarting before the  skein  command works there.)"
    Write-Host "With Ollama, the first reply can take a little while as the model loads."
    Write-Host ""
    if (Test-Path $SkeinExe) {
        Say "Opening Skein..."
        Start-Process -FilePath $SkeinExe -ArgumentList "ui" -WorkingDirectory $env:USERPROFILE -WindowStyle Minimized -ErrorAction SilentlyContinue
    }
}

Install-Skein
