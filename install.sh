#!/usr/bin/env bash
# enterLater installation script
# Installs enterLater to ~/.local/bin/ for the current user.
# No root required.

set -euo pipefail

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
NC='\033[0m'

info()  { echo -e "${BLUE}  →${NC} $*"; }
ok()    { echo -e "${GREEN}  ✓${NC} $*"; }
warn()  { echo -e "${YELLOW}  !${NC} $*"; }
fail()  { echo -e "${RED}  ✗${NC} $*"; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_BIN="${HOME}/.local/bin"
CONFIG_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/enterLater"

echo
echo -e "${BLUE}enterLater installer${NC}"
echo "────────────────────────"
echo

# ── Python ────────────────────────────────────────────────────────────────────
info "Checking Python 3..."
if ! command -v python3 &>/dev/null; then
    fail "python3 not found. Install it first (sudo apt install python3)."
fi
PY_VER=$(python3 -c 'import sys; print(sys.version_info[:2])')
info "Found Python ${PY_VER}"
if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)' 2>/dev/null; then
    ok "Python version OK"
else
    fail "Python 3.8+ required."
fi

# ── System tools ───────────────────────────────────────────────────────────────
info "Checking system tools..."
MISSING_TOOLS=()
for tool in bash base64 pgrep; do
    if command -v "$tool" &>/dev/null; then
        ok "$tool found"
    else
        warn "$tool not found — some features may not work"
        MISSING_TOOLS+=("$tool")
    fi
done

# Optional but commonly used targets
for tool in tmux screen; do
    if command -v "$tool" &>/dev/null; then
        ok "$tool found (target available)"
    else
        warn "$tool not found — '${tool}:' targets will not work"
    fi
done

# ── Install binary ─────────────────────────────────────────────────────────────
info "Installing to ${INSTALL_BIN}/enterLater ..."
mkdir -p "${INSTALL_BIN}"
cp "${SCRIPT_DIR}/enterLater.py" "${INSTALL_BIN}/enterLater"
chmod +x "${INSTALL_BIN}/enterLater"
ok "Binary installed"

# ── Config ────────────────────────────────────────────────────────────────────
if [[ ! -f "${CONFIG_DIR}/config.ini" ]]; then
    info "Installing example config to ${CONFIG_DIR}/config.ini ..."
    mkdir -p "${CONFIG_DIR}"
    cp "${SCRIPT_DIR}/config.example.ini" "${CONFIG_DIR}/config.ini"
    ok "Config installed"
else
    info "Config already exists at ${CONFIG_DIR}/config.ini — skipping"
fi

# ── PATH check ────────────────────────────────────────────────────────────────
echo
if echo ":${PATH}:" | grep -q ":${INSTALL_BIN}:"; then
    ok "${INSTALL_BIN} is already in your PATH"
else
    warn "${INSTALL_BIN} is not in your PATH."
    echo
    echo "  Add it by appending one of these to your shell config:"
    echo
    echo "    # ~/.bashrc  or  ~/.bash_profile"
    echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
    echo
    echo "    # ~/.zshrc"
    echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
    echo
    echo "  Then reload: source ~/.bashrc"
fi

echo
ok "Installation complete!"
echo
echo "  Quick start:"
echo "    enterLater status                          # check environment"
echo "    enterLater set +5m                         # send Enter in 5 minutes"
echo "    enterLater set \"10:30 PM\" --text \"hello\"    # send text+Enter at 10:30 PM"
echo "    enterLater list                            # list pending jobs"
echo "    enterLater --help                          # full usage"
echo
echo "  Config: ${CONFIG_DIR}/config.ini"
echo "  Logs:   \${XDG_STATE_HOME:-~/.local/state}/enterLater/enterLater.log"
echo
