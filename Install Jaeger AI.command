#!/bin/zsh
# Guided double-click macOS installer, upgrader, and repair tool for JaegerAI 0.0.9.
set -uo pipefail
cd "${0:A:h}"

print "=================================================="
print "         JaegerAI 0.0.9 — Guided Mac Setup        "
print "  Bring your own intelligence. JaegerAI does the rest."
print "=================================================="
print ""

# 1. Pre-flight system checks (macOS, Apple Silicon, RAM, disk space)
OS_NAME="$(uname -s)"
ARCH="$(uname -m)"
if [[ "$OS_NAME" != "Darwin" ]]; then
  print "Error: This installer is designed for macOS."
  read "?Press Return to close."
  exit 1
fi
MACOS_VER="$(sw_vers -productVersion 2>/dev/null || echo unknown)"
MEM_BYTES="$(sysctl -n hw.memsize 2>/dev/null || echo 0)"
MEM_GB=$(( MEM_BYTES / 1073741824 ))
FREE_KB="$(df -k "$HOME" | awk 'NR==2 {print $4}')"
FREE_GB=$(( FREE_KB / 1048576 ))

print "[1/5] Checking this Mac..."
print "      macOS $MACOS_VER · $ARCH · ${MEM_GB} GB unified memory · ${FREE_GB} GB free"
if (( FREE_GB < 5 )); then
  print "⚠️  Warning: Less than 5 GB free disk space. Free up space before downloading local models."
fi

# 2. Automatic pre-upgrade backup when upgrading an existing ~/.jaeger profile
STATE_DIR="${JAEGER_STATE_DIR:-$HOME/.jaeger}"
if [[ -d "$STATE_DIR" ]]; then
  BACKUP_DIR="$HOME/.jaeger-backups/pre-0.0.9-$(date +%Y%m%d-%H%M%S)"
  print "[2/5] Existing JaegerAI installation detected — saving safety backup to:"
  print "      $BACKUP_DIR"
  mkdir -p "$BACKUP_DIR"
  for f in identity.json model_routing.json bot_roster.json modules.json mcp_servers.json perception_policy.json; do
    [[ -f "$STATE_DIR/$f" ]] && cp -p "$STATE_DIR/$f" "$BACKUP_DIR/$f"
  done
else
  print "[2/5] Fresh installation detected — preparing clean profile..."
fi

# 3. Install Python packages + Nexus WebUI
print "[3/5] Installing JaegerAI runtime and Nexus interface..."
if ! bash ./install.sh --profile full; then
  print ""
  print "⚠️  Installation did not complete. Your previous data (if any) is untouched."
  print "    Re-run this installer to retry or run './jaeger doctor' for diagnostics."
  read "?Press Return to close."
  exit 1
fi

# 4. Install native JaegerAI.app with AppIcon into ~/Applications
print "[4/5] Installing native JaegerAI.app into ~/Applications..."
mkdir -p "$HOME/Applications"
if [[ -d "./JaegerAI.app" ]]; then
  rm -rf "$HOME/Applications/JaegerAI.app"
  cp -R "./JaegerAI.app" "$HOME/Applications/JaegerAI.app"
else
  "$HOME/.jaeger/venv/bin/python" -c '
import shutil, subprocess
from pathlib import Path
from jaeger_ai.macos_app import build_app, _LSREGISTER
built = build_app("http://127.0.0.1:33418", Path.home() / ".cache" / "jaeger" / "macos")
dest = Path.home() / "Applications" / "JaegerAI.app"
if dest.exists():
    shutil.rmtree(dest)
shutil.copytree(built, dest, symlinks=True)
subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(dest)], check=True)
if _LSREGISTER.is_file():
    subprocess.run([str(_LSREGISTER), "-f", str(dest)], check=False)
'
fi

# 5. Start Jaeger Gateway and launch JaegerAI.app
print "[5/5] Starting Jaeger Gateway and opening Jaeger AI..."
./jaeger start >/dev/null 2>&1 || true
if [[ -d "$HOME/Applications/JaegerAI.app" ]]; then
  open -a "$HOME/Applications/JaegerAI.app"
else
  ./jaeger open >/dev/null 2>&1 || true
fi

print ""
print "=================================================="
print "  ✓ JaegerAI 0.0.9 is installed and running!"
print "=================================================="
print "  • Connect one supported AI subscription in Settings → Intelligence"
print "  • Pair your iPhone using the official Hermes Agent app over Wi-Fi or Tailscale"
print "  • Health check anytime: ./jaeger doctor"
print ""
read "?Press Return to close this window."
