#!/bin/zsh
# The downloaded release carries the compiled app, WebUI and first-party wheels.
set -euo pipefail
umask 077
cd "${0:A:h}"
print "JaegerAI • Guided setup for Apple Silicon"
trap 'print "Setup stopped. Review the error above and double-click the installer to retry."; if [[ -t 0 ]]; then read "?Press Return to close." || true; fi' ZERR
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  print -u2 "This download requires an Apple Silicon Mac."
  exit 1
fi
if [[ ! -f payload/SHA256SUMS ]]; then
  if [[ -d .git && -f frontend/nexus/package-lock.json ]]; then
    print "Developer checkout detected. Installing from source."
    bash ./install.sh --profile full
    exec ./jaeger app
  fi
  print -u2 "Extract the entire Mac release ZIP before opening this installer."
  exit 1
fi
print "[1/5] Checking the download and disk space…"
(( $(df -k "$HOME" | awk 'NR==2 {print $4}') > 2097152 )) || { print -u2 "Free at least 2 GB before continuing."; exit 1; }
(cd payload && shasum -a 256 -c --quiet SHA256SUMS)
codesign --verify --deep --strict JaegerAI.app
root="$HOME/Library/Application Support/JaegerAI"
mkdir -p "$root"
print "[2/5] Preparing Python 3.12. Setup uses the internet for Python and required packages."
# Pinned PyPI wheel for uv 0.9.29, macOS arm64. Verify before extracting any executable.
wheel="$root/uv-0.9.29.whl"
expected=11aad2d15a9e78551f656886ce604810f872fa2452127216f8ff5d75febae26e
if [[ ! -f "$wheel" || "$(shasum -a 256 "$wheel" | cut -d' ' -f1)" != "$expected" ]]; then
  curl --proto '=https' --proto-redir '=https' -fL --retry 3 --connect-timeout 15 -o "$wheel" 'https://files.pythonhosted.org/packages/55/e8/0489cb87d25a9b06ec3b867fecfd32a9a054dcef8c889662c153d20bba3d/uv-0.9.29-py3-none-macosx_11_0_arm64.whl'
fi
[[ "$(shasum -a 256 "$wheel" | cut -d' ' -f1)" == "$expected" ]] || { print -u2 "Python bootstrap checksum mismatch."; exit 1; }
stage="$(mktemp -d "$root/build.XXXXXXXX")"
unzip -p "$wheel" '*/scripts/uv' > "$stage/uv"
chmod 700 "$stage/uv"
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV
export UV_PYTHON_INSTALL_DIR="$root/python" UV_CACHE_DIR="$root/cache"
"$stage/uv" --no-config venv --python 3.12 "$stage/venv"
print "[3/5] Installing the JaegerAI packages. Your conversations stay in your profile."
"$stage/uv" --no-config pip install --python "$stage/venv/bin/python" --only-binary :all: payload/wheels/*.whl
print "[4/5] Checking the installed Gateway and interface."
"$stage/venv/bin/python" -I -B payload/install_mac.py "$stage" "$@"
