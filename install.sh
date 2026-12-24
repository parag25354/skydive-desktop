#!/usr/bin/env bash
# Manual Fedora-first setup. Never run the panel as root.
set -euo pipefail
cd -- "$(dirname -- "$0")"
[[ $(uname -s) == Linux ]] || { echo "Skydive needs Linux." >&2; exit 1; }
[[ $EUID -ne 0 ]] || { echo "Run setup as your desktop user." >&2; exit 1; }
case "${1:-}" in
    --check|--standalone|--no-launch|"") ;;
    *) echo "Usage: bash install.sh [--check|--standalone|--no-launch]" >&2; exit 2 ;;
esac
home="$HOME/.local/share/skydive"
distro=unknown
if [[ -r /etc/os-release ]]; then
    distro=$(awk -F= '$1=="ID" {gsub(/"/, "", $2);print $2;exit}' /etc/os-release)
fi
desktop=${XDG_CURRENT_DESKTOP:-}
py=${SKYDIVE_PYTHON:-python3}
if [[ -z ${SKYDIVE_PYTHON:-} && -x "$home/venv/bin/python" ]]; then
    py="$home/venv/bin/python"
fi
if [[ -z ${SKYDIVE_PYTHON:-} && -s "$home/python-path" ]]; then
    read -r candidate < "$home/python-path"
    if [[ -x $candidate ]]; then py="$candidate"; fi
fi
check() {
    "$py" -B -I - <<'PY'
import sys
sys.path.insert(0,"plugins/skydive")
if sys.version_info < (3, 11):
    sys.exit("Use Python 3.11 or newer.")
from noca_bridge.skydive_gui import Window
from noca_bridge.portal import Portal
from noca_bridge.stream import plugins
if not plugins():
    sys.exit("Missing GStreamer support for PipeWire, video conversion or appsink.")
print("Desktop dependencies ready.")
PY
}
packages=(python3 python3-gobject python3-pillow python3-gstreamer1 pipewire-gstreamer
          gstreamer1-plugins-base gstreamer1-plugins-good xdg-desktop-portal)
case "${desktop,,}" in
    *kde*|*plasma*) packages+=(xdg-desktop-portal-kde) ;;
    *gnome*) packages+=(xdg-desktop-portal-gnome) ;;
esac
echo "Skydive · Linux / $distro / ${XDG_SESSION_TYPE:-desktop}"
if ! check 2>/dev/null; then
    if [[ $distro != fedora ]] || ! command -v dnf >/dev/null; then
        echo "Install the desktop dependencies listed in README.md for your distribution." >&2
        check
        exit 1
    fi
    if ! "$py" -c 'import PySide6.QtWidgets, PySide6.QtNetwork' 2>/dev/null; then
        packages+=(python3-pyside6)
    fi
    echo "Missing dependencies. Fedora command:"
    echo "sudo dnf install ${packages[*]}"
    if [[ ${1:-} == --check || ! -t 0 ]]; then exit 1; fi
    read -r -p "Ask DNF to install these packages? [y/N] " answer
    [[ $answer == y || $answer == Y ]] || exit 1
    sudo dnf install "${packages[@]}"
    check
fi
if [[ ${1:-} == --check ]]; then
    if command -v codex >/dev/null; then echo "Codex CLI found."; else echo "Panel only. Install the Codex CLI to register the plugin."; fi
    exit 0
fi
if [[ ${1:-} != --standalone ]]; then
    command -v codex >/dev/null || { echo "Install the Codex CLI or use bash install.sh --standalone." >&2; exit 1; }
fi
mkdir -p "$home" "$HOME/.local/bin" "$HOME/.local/share/applications"
SKYDIVE_RUNTIME="$(command -v "$py")"
export SKYDIVE_RUNTIME
python3 -B -I setup_linux.py
if [[ ${1:-} != --standalone ]]; then
    if ! codex plugin list --marketplace skydive-linux --json | python3 -c '
import json, sys
from pathlib import Path
entries = json.load(sys.stdin)["installed"]
sys.exit(0 if any(item["name"] == "skydive" and item.get("enabled")
                  and Path(item["source"]["path"]).resolve() == Path("plugins/skydive").resolve()
                  for item in entries) else 1)
'; then
        codex plugin marketplace add "$PWD"
    fi
    codex plugin add skydive@skydive-linux
    python3 -B check_plugin.py
    echo "Open a new Codex chat and ask to open Skydive."
fi
if [[ ${1:-} != --no-launch ]]; then
    if [[ -z ${DISPLAY:-} && -z ${WAYLAND_DISPLAY:-} ]]; then
        echo "Open Skydive from your Linux app menu after signing in."
        exit 0
    fi
    exec "$HOME/.local/bin/skydive"
fi
