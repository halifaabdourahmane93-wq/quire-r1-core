#!/usr/bin/env bash
# =============================================================================
# QUIRE-R1 Core — Local Linux / Chromebook / Termux / iSH Installer
# Installs:
#   1. Executable CLI `quire-r1` into ~/.local/bin/quire-r1 (and $PREFIX/bin on Termux)
#   2. Python package `quire_r1` into user site-packages (PEP 668 safe) or active venv
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCAL_BIN="${HOME}/.local/bin"
PY_BIN="$(command -v python3 || command -v python || true)"

if [[ -z "${PY_BIN}" ]]; then
    echo "[ERROR] python3 not found. Please install Python 3.8+ first." >&2
    exit 1
fi

OS_LABEL="$(uname -s)"
if [[ -n "${TERMUX_VERSION:-}" ]] || [[ "${PREFIX:-}" == *"/com.termux/"* ]]; then
    OS_LABEL="Android (Termux)"
elif [[ -f /etc/alpine-release ]] && grep -qi "ish" /proc/version 2>/dev/null; then
    OS_LABEL="iOS (iSH)"
elif grep -qi "crostini\|cros" /etc/os-release /proc/version 2>/dev/null; then
    OS_LABEL="Linux (Chromebook Crostini)"
fi

echo "=== Installing QUIRE-R1 Core on ${OS_LABEL} ==="
echo "Repository : ${SCRIPT_DIR}"
echo "Python     : ${PY_BIN}"

# -----------------------------------------------------------------------------
# 1. Install `quire-r1` executable into ~/.local/bin (and Termux $PREFIX/bin)
# -----------------------------------------------------------------------------
install_shim() {
    local target_dir="$1"
    local target_file="${target_dir}/quire-r1"
    mkdir -p "${target_dir}"
    cat > "${target_file}" <<EOF
#!${PY_BIN}
"""QUIRE-R1 Core CLI executable."""
import sys

REPO_DIR = "${SCRIPT_DIR}"
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from runtime.quire_r1_cli import main

if __name__ == "__main__":
    raise SystemExit(main())
EOF
    chmod +x "${target_file}"
    echo "[OK] Installed CLI binary: ${target_file}"
}

install_shim "${LOCAL_BIN}"

if [[ -n "${PREFIX:-}" ]] && [[ -d "${PREFIX}" ]]; then
    install_shim "${PREFIX}/bin"
fi

# -----------------------------------------------------------------------------
# 2. Install `quire_r1` Python package locally (PEP 668 aware)
# -----------------------------------------------------------------------------
if [[ -n "${VIRTUAL_ENV:-}" ]] && "${PY_BIN}" -m pip --version >/dev/null 2>&1; then
    "${PY_BIN}" -m pip install --no-build-isolation --no-deps -e "${SCRIPT_DIR}"
    echo "[OK] Installed editable package inside virtualenv (${VIRTUAL_ENV})."
else
    USER_SITE="$("${PY_BIN}" -c 'import site; print(site.getusersitepackages())')"
    mkdir -p "${USER_SITE}"
    printf "%s\n" "${SCRIPT_DIR}" > "${USER_SITE}/quire_r1.pth"
    echo "[OK] Registered quire_r1 in user site-packages: ${USER_SITE}/quire_r1.pth"
fi

# -----------------------------------------------------------------------------
# 3. Verify installation from outside the repository (/tmp)
# -----------------------------------------------------------------------------
(
    cd /tmp
    "${PY_BIN}" -c "from quire_r1 import QuireCoProcessor; c = QuireCoProcessor(); c.fma(1e20); c.fma(1.0); c.fma(1e-20); c.fma(-1e20); c.fma(-1.0); assert c.extract_quire_raw() == 0x00002BCE"
    "${LOCAL_BIN}/quire-r1" --version
)
echo "[OK] Verified Python import ('from quire_r1 import QuireCoProcessor') and CLI from /tmp."

if [[ ":${PATH}:" != *":${LOCAL_BIN}:"* ]]; then
    echo ""
    echo "[NOTE] ${LOCAL_BIN} is not in your current PATH. Add this to ~/.bashrc or ~/.profile:"
    echo "  export PATH=\"\${HOME}/.local/bin:\${PATH}\""
fi

echo "=== QUIRE-R1 Core installation complete! ==="
