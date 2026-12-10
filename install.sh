#!/usr/bin/env bash
# Skein installer for macOS.
#
# Run in Terminal:
#   curl -fsSL https://raw.githubusercontent.com/parameow/skein/main/install.sh | bash
#
# It installs Python if needed, downloads Skein to ~/skein, sets it up, adds the `skein`
# command and puts a Skein app in your Applications folder. Then it sets up the model: by
# default a free local one through Ollama (installed and downloaded for you), or Claude with
# an API key. Run it again any time to update Skein.
#
# Optional: SKEIN_PROVIDER=ollama|anthropic skips the question; SKEIN_BRANCH picks a branch.

# Everything is inside a function, so a half-downloaded script never runs.
install_skein() {
    local BRANCH="${SKEIN_BRANCH:-main}"
    local ROOT="$HOME/skein"
    local APP="$ROOT/app"
    local VENV="$ROOT/venv"
    local BIN="$ROOT/bin"
    local DATA="${SKEIN_HOME:-${AQUA_HOME:-$HOME/.skein}}"
    local PYTHON_PKG="https://www.python.org/ftp/python/3.12.8/python-3.12.8-macos11.pkg"
    local OLLAMA_ZIP="https://ollama.com/download/Ollama-darwin.zip"

    say() { printf '\033[36m==> %s\033[0m\n' "$*"; }
    fail() { printf '\033[31mERROR: %s\033[0m\n' "$*"; }
    # Questions are read from the keyboard, not from the piped script.
    ask() {
        local reply=""
        if [ -r /dev/tty ]; then read -r -p "$1" reply < /dev/tty || reply=""; fi
        printf '%s' "$reply"
    }

    if [ "$(uname -s)" != "Darwin" ]; then
        fail "This installer is for macOS. On Linux, follow the steps under 'macOS and Linux' in the README."
        return 1
    fi

    echo
    printf '\033[36mInstalling Skein\033[0m\n\n'

    # A Python 3.10+ interpreter, or nothing. (The /usr/bin/python3 that ships with macOS
    # is often 3.9, too old.)
    find_python() {
        local c
        for c in python3.13 python3.12 python3.11 python3.10 \
                 /opt/homebrew/bin/python3 /usr/local/bin/python3 \
                 /Library/Frameworks/Python.framework/Versions/3.1[0-9]/bin/python3 python3; do
            # Without Apple's developer tools, even asking /usr/bin/python3 its version pops up
            # an "install developer tools" window, so only ask it when they're there.
            if [ "$(command -v "$c" 2>/dev/null)" = /usr/bin/python3 ] && ! xcode-select -p >/dev/null 2>&1; then
                continue
            fi
            if command -v "$c" >/dev/null 2>&1 &&
               "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
                command -v "$c"
                return 0
            fi
        done
        return 1
    }

    # 1. Python
    local PY
    if ! PY="$(find_python)"; then
        say "Python 3.10+ not found. Installing Python 3.12..."
        if command -v brew >/dev/null 2>&1; then
            brew install python@3.12
        else
            local pkg="${TMPDIR:-/tmp}/skein-python.pkg"
            if ! curl -fsSL "$PYTHON_PKG" -o "$pkg"; then
                fail "Couldn't download Python. Install it from https://www.python.org/downloads/, then run this installer again."
                return 1
            fi
            echo "The Python installer will open. Click through it, then come back here."
            open -W "$pkg"
            rm -f "$pkg"
        fi
        if ! PY="$(find_python)"; then
            fail "Python was installed but couldn't be found. Close this Terminal window, open a new one and run the installer again."
            return 1
        fi
    fi
    say "Using Python: $PY"

    # 2. Close any Skein that is still running, then download the new one
    pkill -f "$VENV/bin/" >/dev/null 2>&1 && sleep 1
    say "Downloading Skein..."
    local tmp
    tmp="$(mktemp -d "${TMPDIR:-/tmp}/skein-download.XXXXXX")" || { fail "Couldn't make a temporary folder."; return 1; }
    if ! curl -fsSL "https://github.com/parameow/skein/archive/refs/heads/$BRANCH.tar.gz" -o "$tmp/skein.tar.gz" ||
       ! tar -xzf "$tmp/skein.tar.gz" -C "$tmp"; then
        fail "Downloading Skein failed. Check your internet connection and run the installer again."
        rm -rf "$tmp"
        return 1
    fi
    local src
    src="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
    mkdir -p "$ROOT"
    rm -rf "$APP"
    mv "$src" "$APP"
    rm -rf "$tmp"

    # 3. Install into its own Python environment
    if [ ! -x "$VENV/bin/python" ]; then
        say "Creating a Python environment for Skein..."
        "$PY" -m venv "$VENV" || { fail "Couldn't create the Python environment."; return 1; }
    fi
    say "Installing Skein and its dependencies..."
    if ! "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade "$APP" ||
       ! "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps "$APP"; then
        fail "pip install failed (see the messages above)."
        return 1
    fi

    # 4. The `skein` command, for new Terminal windows
    mkdir -p "$BIN"
    ln -sf "$VENV/bin/skein" "$BIN/skein"
    local line='export PATH="$HOME/skein/bin:$PATH"  # added by the Skein installer'
    local profile
    for profile in "$HOME/.zprofile" "$HOME/.bash_profile"; do
        if [ "$profile" = "$HOME/.bash_profile" ] && [ ! -f "$profile" ]; then continue; fi
        if ! grep -qs 'skein/bin' "$profile"; then printf '\n%s\n' "$line" >> "$profile"; fi
    done
    export PATH="$BIN:$PATH"

    # Writes provider (and optionally ollama_model) into ~/.skein/config.json, keeping the rest.
    set_provider() {
        mkdir -p "$DATA"
        "$VENV/bin/python" - "$DATA/config.json" "$1" "${2:-}" <<'PY'
import json, sys
path, provider, model = sys.argv[1:4]
try:
    with open(path, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    if not isinstance(cfg, dict):
        cfg = {}
except (OSError, ValueError):
    cfg = {}
cfg["provider"] = provider
if model:
    cfg["ollama_model"] = model
with open(path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2)
PY
    }

    find_ollama() {
        if command -v ollama >/dev/null 2>&1; then command -v ollama; return 0; fi
        local p
        for p in /Applications/Ollama.app/Contents/Resources/ollama "$HOME/Applications/Ollama.app/Contents/Resources/ollama"; do
            if [ -x "$p" ]; then echo "$p"; return 0; fi
        done
        return 1
    }
    ollama_up() { curl -fsS -m 3 http://127.0.0.1:11434/api/version >/dev/null 2>&1; }

    # Installs Ollama if needed, starts it, and downloads a model that fits this Mac.
    setup_ollama() {
        local ollama
        if ! ollama="$(find_ollama)"; then
            say "Installing Ollama..."
            local zip="${TMPDIR:-/tmp}/Ollama-darwin.zip"
            if ! curl -fsSL "$OLLAMA_ZIP" -o "$zip"; then
                fail "Couldn't download Ollama. Install it from https://ollama.com/download, then run this installer again."
                return 1
            fi
            local dest=/Applications
            [ -w "$dest" ] || { dest="$HOME/Applications"; mkdir -p "$dest"; }
            rm -rf "$dest/Ollama.app"
            ditto -x -k "$zip" "$dest" && rm -f "$zip"
            if ! ollama="$(find_ollama)"; then
                fail "Ollama didn't install. Install it from https://ollama.com/download, then run this installer again."
                return 1
            fi
        fi
        say "Using Ollama: $ollama"
        if ! ollama_up; then
            say "Starting Ollama..."
            open -a Ollama >/dev/null 2>&1 || ("$ollama" serve >/dev/null 2>&1 &)
            local i
            for i in $(seq 1 30); do ollama_up && break; sleep 1; done
            if ! ollama_up; then
                fail "Ollama didn't start. Open the Ollama app from your Applications folder, then run this installer again."
                return 1
            fi
        fi
        local bytes gb model="qwen3:8b"
        bytes="$(sysctl -n hw.memsize 2>/dev/null || echo 0)"
        gb=$(( bytes / 1073741824 ))
        if [ "$gb" -gt 0 ] && [ "$gb" -lt 12 ]; then model="qwen3:4b"; fi
        if [ "$gb" -gt 0 ]; then say "This Mac has about $gb GB of memory, so Skein will use $model."; fi
        say "Downloading $model (a few GB; this is the slow part)..."
        if ! "$ollama" pull "$model"; then
            fail "Downloading the model failed. Check your internet connection and run this installer again."
            return 1
        fi
        set_provider ollama "$model"
        say "Skein is set to use $model through Ollama."
    }

    setup_api_key() {
        if [ -n "${ANTHROPIC_API_KEY:-}" ] || grep -qs 'ANTHROPIC_API_KEY' "$HOME/.zprofile"; then
            say "Found your Anthropic API key."
            return 0
        fi
        echo
        echo "Skein needs an Anthropic API key. Create one at https://platform.claude.com (API keys)."
        echo "It's saved in ~/.zprofile so you only enter it once."
        local key=""
        if [ -r /dev/tty ]; then
            read -r -s -p "Paste your API key (it starts with sk-ant-) and press Enter: " key < /dev/tty || key=""
            echo
        fi
        key="$(printf '%s' "$key" | tr -d '[:space:]')"
        if [ -n "$key" ]; then
            printf '\nexport ANTHROPIC_API_KEY=%q  # added by the Skein installer\n' "$key" >> "$HOME/.zprofile"
            chmod 600 "$HOME/.zprofile"
            export ANTHROPIC_API_KEY="$key"
            say "API key saved."
        else
            echo "No key entered. You can run the installer again later to add one."
        fi
    }

    # 5. Choose how Skein thinks: a free local model (Ollama) or Claude (paid API)
    local choice="${SKEIN_PROVIDER:-}"
    if [ -z "$choice" ]; then
        echo
        echo "How should Skein run?"
        echo "  1) Free, on this Mac, with Ollama (no account or API key needed)"
        echo "  2) Claude, through the Anthropic API (smarter, but pay-as-you-go)"
        choice="$(ask "Type 1 or 2 and press Enter (just Enter = 1): ")"
    fi
    case "$choice" in
        2|anthropic|claude) set_provider anthropic; setup_api_key ;;
        *) setup_ollama || return 1 ;;
    esac

    # 6. A Skein app in your Applications folder that opens the app window. It runs
    #    `skein ui` in a Terminal window: close that window to quit Skein.
    local apps="$HOME/Applications" made=""
    mkdir -p "$apps"
    rm -rf "$apps/Skein.app"
    if command -v osacompile >/dev/null 2>&1 &&
       osacompile -o "$apps/Skein.app" \
           -e 'tell application "Terminal"' \
           -e 'activate' \
           -e 'do script "clear; exec \"$HOME/skein/venv/bin/skein\" ui"' \
           -e 'end tell' >/dev/null 2>&1; then
        local icon="$APP/skein/web/static/icon.png"
        if [ -f "$icon" ] && sips -s format icns "$icon" --out "$apps/Skein.app/Contents/Resources/applet.icns" >/dev/null 2>&1; then
            touch "$apps/Skein.app"
        fi
        made=1
    fi

    echo
    printf '\033[32mSkein is installed.\033[0m\n'
    if [ -n "$made" ]; then
        echo "Open Skein from your Applications folder (or search for it with Cmd+Space)."
        echo "It opens a small Terminal window that keeps Skein running: close that window to quit."
    fi
    echo "Or type  skein ui  for the app window, or  skein  to chat right here in the terminal."
    echo "(Terminal windows that were already open need restarting before the  skein  command works there.)"
    echo "With Ollama, the first reply can take a little while as the model loads."
    echo
    if [ -n "$made" ]; then
        say "Opening Skein..."
        open "$apps/Skein.app" >/dev/null 2>&1 || true
    fi
}

install_skein "$@"
