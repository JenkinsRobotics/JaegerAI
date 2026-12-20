"""The native WebKit host must be able to request the macOS microphone prompt."""

import plistlib
import unittest
from pathlib import Path


class MacOSMicrophoneManifestTest(unittest.TestCase):
    def test_native_info_plist_explains_microphone_use(self):
        path = Path(__file__).resolve().parents[2] / "apps" / "macos" / "Info.plist"
        with path.open("rb") as file:
            description = plistlib.load(file).get("NSMicrophoneUsageDescription")
        self.assertIsInstance(description, str)
        self.assertTrue(description.strip())
