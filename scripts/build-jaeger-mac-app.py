#!/usr/bin/env python3
"""Build the native macOS `~/Applications/Jaeger AI.app` launcher bundle.

Compiles a tiny Mach-O host executable inside `Jaeger AI.app/Contents/MacOS/Jaeger AI`
that loads libpython from the active Jaeger venv in-process so macOS Dock, ⌘Tab,
Spotlight, and Menu Bar identify the running app natively as "Jaeger AI" with
its official AppIcon.icns instead of `python3.12`.
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_BUNDLE = Path.home() / "Applications" / "Jaeger AI.app"
ICON_SRC = REPO_ROOT / "jaeger_ai" / "interfaces" / "macos-shell" / "Resources" / "AppIcon.icns"
MACOS_DESIGNATED_REQUIREMENT = '=designated => identifier "com.jenkinsrobotics.JaegerAI"'

LAUNCHER_C = r"""
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef int (*py_bytes_main_fn)(int, char **);

int main(int argc, char **argv) {
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    setenv("PYTHONUNBUFFERED", "1", 1);
    setenv("PYTHONHOME", JAEGER_PYTHON_HOME, 1);
    setenv("VIRTUAL_ENV", JAEGER_VENV_DIR, 1);
    setenv("JAEGER_VENV", JAEGER_VENV_DIR, 1);
    setenv("JAEGER_VENV_SITE", JAEGER_SITE_DIR, 1);
    setenv("JAEGER_REPO_ROOT", JAEGER_REPO_DIR, 1);
    if (chdir(JAEGER_REPO_DIR) != 0) {
        perror("chdir");
    }

    void *handle = dlopen(JAEGER_LIBPYTHON, RTLD_NOW | RTLD_GLOBAL);
    if (!handle) {
        fprintf(stderr, "Jaeger AI launcher: dlopen(%s) failed: %s\n", JAEGER_LIBPYTHON, dlerror());
        return 1;
    }
    py_bytes_main_fn py_main = (py_bytes_main_fn)dlsym(handle, "Py_BytesMain");
    if (!py_main) {
        fprintf(stderr, "Jaeger AI launcher: Py_BytesMain not found: %s\n", dlerror());
        return 1;
    }

    const char *boot =
        "import os, site, sys; "
        "sys.path.insert(0, os.environ['JAEGER_REPO_ROOT']); "
        "site.addsitedir(os.environ['JAEGER_VENV_SITE']); "
        "from jaeger_ai.interfaces.nexus.__main__ import main; "
        "main(sys.argv[1:])";

    char **py_argv = (char **)calloc((size_t)argc + 6, sizeof(char *));
    if (!py_argv) return 1;
    int out = 0;
    py_argv[out++] = argv[0];
    py_argv[out++] = "-B";
    py_argv[out++] = "-u";
    py_argv[out++] = "-c";
    py_argv[out++] = (char *)boot;
    for (int i = 1; i < argc; i++) {
        // Strip macOS Finder/LaunchServices -psn_* process serial number arg
        if (strncmp(argv[i], "-psn_", 5) == 0) continue;
        py_argv[out++] = argv[i];
    }
    int rc = py_main(out, py_argv);
    free(py_argv);
    return rc;
}
"""


def _c_str(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def main() -> int:
    if sys.platform != "darwin":
        print("Jaeger AI.app bundle is macOS-only.", file=sys.stderr)
        return 1

    venv_dir = Path(os.environ.get("JAEGER_VENV") or (Path.home() / ".jaeger" / "venv")).expanduser().resolve()
    site_dir = Path(sysconfig.get_paths()["purelib"]).resolve()
    libdir = Path(sysconfig.get_config_var("LIBDIR") or "").resolve()
    ldlib = sysconfig.get_config_var("LDLIBRARY") or "libpython3.12.dylib"
    libpython = libdir / ldlib
    if not libpython.is_file():
        print(f"Could not find libpython at {libpython}", file=sys.stderr)
        return 1

    version_source = (REPO_ROOT / "jaeger_ai" / "__init__.py").read_text(encoding="utf-8")
    version_match = re.search(r'^__version__ = "([^"]+)"$', version_source, re.MULTILINE)
    if version_match is None:
        print("Could not determine Jaeger AI version.", file=sys.stderr)
        return 1
    version = version_match.group(1)
    build_version = "".join(re.findall(r"\d+", version)) or "1"

    contents = APP_BUNDLE / "Contents"
    macos_dir = contents / "MacOS"
    res_dir = contents / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    # Copy official Jaeger AI icon
    if ICON_SRC.is_file():
        shutil.copy2(ICON_SRC, res_dir / "AppIcon.icns")

    # Write Info.plist
    info_plist = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "Jaeger AI",
        "CFBundleExecutable": "Jaeger AI",
        "CFBundleIconFile": "AppIcon",
        "CFBundleIdentifier": "com.jenkinsrobotics.JaegerAI",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "Jaeger AI",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": build_version,
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "Jaeger AI uses the microphone when you press to speak.",
        "NSCameraUsageDescription": "Jaeger AI uses the camera when Droid Vision is enabled.",
        "NSCalendarsFullAccessUsageDescription": "Jaeger reads your calendars when you ask about events or index your schedule.",
        "NSCalendarsUsageDescription": "Jaeger reads your calendars when you ask about events.",
        "NSAppleEventsUsageDescription": "Jaeger AI uses approved automation tools to work with your Apple apps on this Mac.",
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info_plist))

    # Compile Mach-O launcher binary
    exe_path = macos_dir / "Jaeger AI"
    with tempfile.TemporaryDirectory() as td:
        c_file = Path(td) / "launcher.c"
        c_file.write_text(LAUNCHER_C, encoding="utf-8")
        cmd = [
            "cc",
            "-O2",
            f"-DJAEGER_PYTHON_HOME={_c_str(sys.base_prefix)}",
            f"-DJAEGER_VENV_DIR={_c_str(str(venv_dir))}",
            f"-DJAEGER_SITE_DIR={_c_str(str(site_dir))}",
            f"-DJAEGER_REPO_DIR={_c_str(str(REPO_ROOT))}",
            f"-DJAEGER_LIBPYTHON={_c_str(str(libpython))}",
            "-o",
            str(exe_path),
            str(c_file),
        ]
        subprocess.run(cmd, check=True)

    # Keep a stable designated requirement across local ad-hoc rebuilds so TCC
    # permissions follow Jaeger AI instead of being pinned to a changing cdhash.
    subprocess.run(
        [
            "codesign",
            "--force",
            "--deep",
            "--sign",
            "-",
            "--requirements",
            MACOS_DESIGNATED_REQUIREMENT,
            str(APP_BUNDLE),
        ],
        check=True,
        capture_output=True,
    )
    # Refresh LaunchServices icon cache for the bundle
    lsreg = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
    if Path(lsreg).is_file():
        subprocess.run([lsreg, "-f", str(APP_BUNDLE)], check=False, capture_output=True)

    print(f"Built native macOS app bundle: {APP_BUNDLE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
