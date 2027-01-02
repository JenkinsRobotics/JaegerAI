---
name: jaeger-mobile-layout
version: 1.0.0
author: Jaeger AI
license: MIT
description: Diagnose mobile clipping, keyboard and rotation defects.
triggers: [mobile layout, clipped composer, blank screen, cover display, keyboard hides chat, responsive layout]
metadata:
  hermes:
    tags: [jaeger, verification]
    related_skills: [verification-before-completion]
---

# Mobile layout diagnosis

## When to Use

Use when content disappears, scrolls under the keyboard or clips in a phone, folded display or tablet window. Preserve the product's existing interaction patterns.

## Test the smallest failing transition

1. Record the app and served WebUI revisions separately. Capture the current tab, orientation, safe insets and effective viewport. Check the empty composer and an existing chat without sending any text.
2. From a trusted Jaeger checkout, run the offline layout gate against a disposable production build. Supply real paths for DIST and EVIDENCE outside the repo.

```sh
~/.jaeger/venv/bin/python -B frontend/nexus/scripts/check-duo-containment.py --dist "$DIST" --screenshots "$EVIDENCE" --json "$EVIDENCE/geometry.json"
```

3. In the browser vary visible height independently from layout height. Check native keyboard overlap, visual viewport offset, scroll position, focus zoom and the drawer containing the field. Trace sizing through frontend/nexus/src/shell/keyboardViewport.ts and the native JaegerKeyboardObserver. Check that a resize already accounted for is not deducted again.
4. Use jaeger-ios-device for physical checks. Measure orientation on every capture. Require visible software keys, an unobscured field and accessible send and dismiss controls. Check the screenshots as well as the test result. Typed text injected by automation can dismiss the keyboard.
5. Reproduce search → dismiss → new group, workspace → folder, landscape → model menu and rotation back. Check for inherited zoom and clipped actions. Record exact failures before editing. Retest the same transition and the adjacent size class. Mark hardware acceptance pending when only emulation ran.
