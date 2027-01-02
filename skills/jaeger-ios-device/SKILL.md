---
name: jaeger-ios-device
version: 1.0.0
author: Jaeger AI
license: MIT
description: Test or install Jaeger on a paired iPhone, Duo or iPad.
triggers: [reopen the app on my Duo, iPhone app, iPad app, Duo keyboard, remote iOS testing, Xcode device, iOS signing]
metadata:
  hermes:
    tags: [ios, iphone, ipad, duo, xcode, keyboard, signing, wifi, devices]
    related_skills: [jaeger-design-gate]
---

# Jaeger iOS device checks

## When to Use

Use on the paired Mac for remote Jaeger app testing, Wi-Fi updates, login persistence, signing expiry, model picker checks and keyboard or orientation problems on physical iPhones and iPads. Use the existing terminal tool with the owner's normal execution policy. No cloud model is needed to run the checks.

## Procedure

1. Run the private helper with the Jaeger environment. Use the exact enrolled label from the list. Never guess another phone when a target is missing or locked.

```sh
~/.jaeger/venv/bin/python -B ~/.jaeger/ios-tools/scripts/ios_device.py list
~/.jaeger/venv/bin/python -B ~/.jaeger/ios-tools/scripts/ios_device.py status "DEVICE LABEL"
```

2. For a requested action replace status with one action below and append --confirm only when the owner authorized that action for this device. Respect tool approvals. If the helper is absent, use the same command with scripts/ios_device.py from the trusted Jaeger release root.
3. Use open to foreground Jaeger. Use check only for an authorized restart. It terminates the current Jaeger process and verifies a fresh native launch receipt, HTTPS, persistent login and rendered page. Preserve unsent work.
4. When the owner requests a complete cover audit, use cover once in an empty direct chat with Jaeger in front. This batches navigation, keyboard and model checks into a single temporary runner installation. Prefer deterministic receipts over repeated model calls. Stop on the first failure and repeat only that check after a fix. Obtain authorization for temporary Xcode testing. For narrower requests use screen for a screenshot, navigation for the seven cover destinations, models for the picker in the current direct chat, or keyboard for both orientations in an empty direct chat. Start with the expected screen visible and the device unlocked. These checks use the existing runner profile. They may move focus. They do not submit prompts. Stop on a missing prerequisite, preserve the receipt and avoid retry loops.
5. For an approved in-place update use install with --bundle pointing to the specific reviewed signed JaegerIOS.app on the Mac. Verify the approved build and keep the previous signed bundle first. The app must be closed. Check the signing deadlines, then use check after installation. Installation success alone does not prove login. Do not uninstall Jaeger, register devices, create signing profiles, or change account settings. Keep the scheduled renewal separate.
6. Read the JSON result and inspect the private Audit.xcresult in the evidence folder. Report the actual screen sizes, keyboard visibility and failed or untested checks. A successful screenshot alone does not prove usability. Keep private images, credentials, device IDs and raw Xcode logs local. Do not share them with other agents or providers.
