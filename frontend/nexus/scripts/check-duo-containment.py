#!/usr/bin/env python3
"""Automated Playwright regression check for JaegerAI Nexus iPhone Duo & narrow-viewport containment.

Verifies every Duo screen-fit guarantee across iPhone Duo Cover (portrait/landscape/rotated-180),
Duo Inner Unfolded (portrait/landscape), iPad, and Mac desktop viewports with simulated hardware
safe-area / Dynamic Island insets, offline mocked Gateway APIs, and interactive Group Room +
Group Settings Drawer checks.

Usage:
    ~/.jaeger/venv/bin/python -B frontend/nexus/scripts/check-duo-containment.py \
        --dist frontend/nexus/dist [--screenshots /path/to/dir]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright

GROUP_ID = "duo_audit_1"
SESSION_ID = f"sess_group_{GROUP_ID}"

MOCK_AGENTS = [
    {"agent_id": "jaeger", "id": "jaeger", "name": "Jaeger", "role": "lead", "model": "claude-sonnet-4-6", "status": "idle"},
    {"agent_id": "design", "id": "design", "name": "Design", "role": "specialist", "model": "gpt-5.4", "status": "idle"},
    {"agent_id": "swe", "id": "swe", "name": "SWE", "role": "specialist", "model": "gemini-2.5-pro", "status": "idle"},
]

MOCK_SESSIONS = [
    {
        "session_id": SESSION_ID,
        "title": "Duo UI Architecture War Room",
        "status": "active",
        "pinned": True,
        "agent_id": "jaeger",
        "metadata": {"kind": "group", "group_id": GROUP_ID, "agent_ids": ["jaeger", "design", "swe"]},
        "created_at": 1767130000,
        "updated_at": 1767135000,
    },
    {
        "session_id": "sess-direct-1",
        "title": "Direct Chat with Jaeger",
        "status": "active",
        "is_home": True,
        "agent_id": "jaeger",
        "created_at": 1767120000,
        "updated_at": 1767131000,
    },
]

MOCK_GROUP_SETTINGS = {
    "ok": True,
    "group": {
        "group_id": GROUP_ID,
        "id": GROUP_ID,
        "session_id": SESSION_ID,
        "title": "Duo UI Architecture War Room",
        "members": [
            {"id": "jaeger", "member_id": "jaeger", "display_name": "Jaeger", "name": "Jaeger", "kind": "agent", "role": "leader"},
            {"id": "design", "member_id": "design", "display_name": "Design", "name": "Design", "kind": "agent", "role": "member"},
            {"id": "swe", "member_id": "swe", "display_name": "SWE", "name": "SWE", "kind": "agent", "role": "member"},
        ],
    },
    "settings": {
        "conversation_mode": "natural",
        "speaker_selection": "intelligent",
        "default_leader": "jaeger",
        "room_paused": False,
        "auto_participation": True,
        "agent_discussion": True,
        "independent_thinking": True,
        "suppress_repetitive": True,
        "allow_disagreements": True,
        "allow_silence": True,
        "owner_interruption": True,
        "auto_followups": 2,
        "max_rounds": 4,
        "response_delay": "adaptive",
        "participation_balance": "balanced",
        "shared_room_history": True,
        "individual_agent_memory": True,
        "shared_project_knowledge": True,
        "cross_room_memory": "opt_in",
        "agent_configs": {
            "jaeger": {"muted": False, "model": "claude-sonnet-4-6", "personality": "pragmatic", "speaking_weight": 1.0, "tool_permission": "default"},
            "design": {"muted": False, "model": "gpt-5.4", "personality": "visual", "speaking_weight": 1.0, "tool_permission": "read_only"},
            "swe": {"muted": True, "model": "gemini-2.5-pro", "personality": "rigorous", "speaking_weight": 0.8, "tool_permission": "full"},
        },
    },
}

MOCK_PRESETS = {
    "ok": True,
    "modes": ["natural", "casual", "round_robin", "independent", "debate", "consensus", "collaboration", "lead_reviewer", "mention_only", "custom"],
    "speaker_selections": ["intelligent", "round_robin", "weighted_random", "leader_first", "mention_only"],
    "global_defaults": MOCK_GROUP_SETTINGS["settings"],
    "presets": [{"id": "preset-1", "name": "Natural Team", "description": "Intelligent routing", "settings": MOCK_GROUP_SETTINGS["settings"]}],
}

VIEWPORTS = [
    # 879 x 1280 physical cover with the keyboard and its accessory bar covering 702 rows.
    {"id": "duo-cover-small-portrait", "w": 293, "h": 427, "keyboard": 234, "expectEdge": "right", "isCoverPortrait": True,
     "safe": {"top": 12, "right": 56, "bottom": 24, "left": 0, "trailing": 56, "islandBottom": 96, "ios": True}},
    {"id": "duo-cover-medium-portrait", "w": 440, "h": 640, "keyboard": 351, "expectEdge": "right", "isCoverPortrait": True,
     "safe": {"top": 12, "right": 56, "bottom": 24, "left": 0, "trailing": 56, "islandBottom": 144, "ios": True}},
    {"id": "duo-cover-narrow-portrait", "w": 344, "h": 882, "expectEdge": "right", "isCoverPortrait": True,
     "safe": {"top": 12, "right": 56, "bottom": 24, "left": 0, "trailing": 56, "islandBottom": 180, "ios": True}},
    {"id": "duo-cover-spec-portrait", "w": 360, "h": 780, "expectEdge": "right", "isCoverPortrait": True,
     "safe": {"top": 12, "right": 56, "bottom": 24, "left": 0, "trailing": 56, "islandBottom": 180, "ios": True}},
    {"id": "duo-cover-spec-portrait-left", "w": 360, "h": 780, "expectEdge": "left", "isCoverPortrait": True,
     "safe": {"top": 12, "right": 0, "bottom": 24, "left": 56, "trailing": 0, "islandBottom": 180, "ios": True}},
    {"id": "duo-cover-logical-portrait", "w": 466, "h": 678, "expectEdge": "right", "isCoverPortrait": True,
     "safe": {"top": 12, "right": 56, "bottom": 24, "left": 0, "trailing": 56, "islandBottom": 180, "ios": True}},
    {"id": "duo-cover-spec-landscape", "w": 780, "h": 360, "expectEdge": "right", "isShortLandscape": True,
     "safe": {"top": 0, "right": 52, "bottom": 21, "left": 52, "trailing": 0, "islandBottom": 0, "ios": True}},
    {"id": "duo-cover-narrow-landscape", "w": 882, "h": 344, "expectEdge": "right", "isShortLandscape": True,
     "safe": {"top": 0, "right": 52, "bottom": 21, "left": 52, "trailing": 0, "islandBottom": 0, "ios": True}},
    {"id": "duo-inner-portrait", "w": 768, "h": 840, "expectEdge": "top",
     "safe": {"top": 54, "right": 0, "bottom": 24, "left": 0, "trailing": 0, "islandBottom": 0, "ios": True}},
    {"id": "duo-inner-landscape", "w": 840, "h": 768, "expectEdge": "right",
     "safe": {"top": 0, "right": 56, "bottom": 20, "left": 0, "trailing": 56, "islandBottom": 140, "ios": True}},
    {"id": "duo-inner-logical-landscape", "w": 932, "h": 655, "expectEdge": "right",
     "safe": {"top": 0, "right": 56, "bottom": 20, "left": 0, "trailing": 56, "islandBottom": 140, "ios": True}},
    {"id": "ipad-portrait", "w": 820, "h": 1180, "expectEdge": "none",
     "safe": {"top": 24, "right": 0, "bottom": 20, "left": 0, "trailing": 0, "islandBottom": 0, "ios": True}},
    {"id": "ipad-landscape", "w": 1180, "h": 820, "expectEdge": "none",
     "safe": {"top": 24, "right": 0, "bottom": 20, "left": 0, "trailing": 0, "islandBottom": 0, "ios": True}},
    {"id": "mac-compact", "w": 800, "h": 600, "expectEdge": "none",
     "safe": {"top": 0, "right": 0, "bottom": 0, "left": 0, "trailing": 0, "islandBottom": 0, "ios": False}},
    {"id": "mac-desktop", "w": 1440, "h": 900, "expectEdge": "none",
     "safe": {"top": 0, "right": 0, "bottom": 0, "left": 0, "trailing": 0, "islandBottom": 0, "ios": False}},
]

MEASURE_JS = """(safe) => {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const docEl = document.documentElement;
  const hOverflowDoc = docEl.scrollWidth - vw;
  const hOverflowBody = document.body.scrollWidth - vw;
  const islandEdge = docEl.dataset.islandEdge || "none";
  const islandClearTop = parseFloat(getComputedStyle(docEl).getPropertyValue("--jg-island-clear-top")) || 0;
  const interactiveSel = "button, a[href], input, select, textarea, [role=button], [role=tab], summary";
  const clipped = [];
  const safeViolations = [];
  const safeTop = safe.top || 0;
  const safeRight = safe.right || 0;
  const safeBottom = safe.bottom || 0;
  const safeLeft = safe.left || 0;

  function isVerticallyScrolledOut(el, r) {
    let cur = el;
    while (cur && cur !== document.body) {
      const ccs = getComputedStyle(cur);
      if (ccs.position === "fixed") return false;
      const p = cur.parentElement;
      if (!p || p === document.body) return false;
      const pcs = getComputedStyle(p);
      if (pcs.overflowY === "auto" || pcs.overflowY === "scroll") {
        const pr = p.getBoundingClientRect();
        if (r.top >= pr.bottom - 1 || r.bottom <= pr.top + 1) return true;
      }
      cur = p;
    }
    return false;
  }

  for (const el of document.querySelectorAll(interactiveSel)) {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    const isCompact = vw < 600 || (vh < 500 && vw <= 960);
    if (el.closest(".jg-sidebar") && document.querySelector(".jg-shell")?.getAttribute("data-drawer") !== "true" && isCompact) continue;
    if (el.closest(".nx-chat-rail-host") && !el.closest("[data-open=true]") && isCompact) continue;
    if (isVerticallyScrolledOut(el, r)) continue;

    const inHScroll = Boolean(el.closest(".nx-group-bar-left"));
    if ((r.left < -1 || r.right > vw + 1 || r.top < -1 || r.bottom > vh + 1) && !inHScroll) {
      clipped.push({
        label: (el.getAttribute("aria-label") || el.textContent || el.tagName).trim().slice(0, 40),
        rect: { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom) },
      });
    }

    if (el.closest(".nx-group-drawer")) {
      const lbl = (el.getAttribute("aria-label") || el.textContent || el.tagName).trim().slice(0, 40);
      if (safeTop > 0 && r.top < safeTop - 1 && r.top >= 0) safeViolations.push({ edge: "top", label: lbl, val: Math.round(r.top), limit: safeTop });
      if (safeBottom > 0 && r.bottom > vh - safeBottom + 1 && r.bottom <= vh) safeViolations.push({ edge: "bottom", label: lbl, val: Math.round(r.bottom), limit: vh - safeBottom });
      if (safeRight > 0 && r.right > vw - safeRight + 1 && r.right <= vw) safeViolations.push({ edge: "right", label: lbl, val: Math.round(r.right), limit: vw - safeRight });
      if (safeLeft > 0 && r.left < safeLeft - 1 && r.left >= 0) safeViolations.push({ edge: "left", label: lbl, val: Math.round(r.left), limit: safeLeft });
    }
  }

  const rectOf = (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height), sw: el.scrollWidth, cw: el.clientWidth };
  };
  const coverBtns = [...document.querySelectorAll(".jg-cover-rail button")].map((b) => {
    const r = b.getBoundingClientRect();
    return { label: b.getAttribute("aria-label") || "", t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right) };
  });
  const drawerBody = document.querySelector(".nx-group-drawer-body");
  return {
    vw, vh, hOverflowDoc, hOverflowBody, islandEdge, islandClearTop,
    clipped, safeViolations, coverBtns,
    drawerOverflow: drawerBody ? drawerBody.scrollWidth - drawerBody.clientWidth : 0,
    groupBar: rectOf(".nx-group-bar"),
    transcript: rectOf(".nx-chat-transcript"),
    composer: rectOf(".nx-chat-composer, .nx-composer"),
    sendBtn: rectOf(".nx-chat-send"),
    input: rectOf(".nx-chat-input, textarea"),
    groupDrawer: rectOf(".nx-group-drawer"),
  };
}"""


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def handle_route(route, _req, base_url: str) -> None:
    url = route.request.url
    if url.startswith(base_url) and "/v1/" not in url and "/api/" not in url:
        route.continue_()
        return
    if "/v1/health" in url:
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "status": "ok"}))
        return
    if "/v1/sessions/groups" in url:
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "ok": True,
            "groups": [{"group_id": GROUP_ID, "session_id": SESSION_ID, "title": "Duo UI Architecture War Room", "updated_at": 1767135000, "members": MOCK_GROUP_SETTINGS["group"]["members"], "conversation_mode": "natural", "room_paused": False}],
        }))
        return
    if "/v1/sessions" in url and route.request.method == "GET":
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "sessions": MOCK_SESSIONS}))
        return
    if f"/v1/groups/{GROUP_ID}/settings" in url:
        route.fulfill(status=200, content_type="application/json", body=json.dumps(MOCK_GROUP_SETTINGS))
        return
    if "/v1/groups/presets" in url:
        route.fulfill(status=200, content_type="application/json", body=json.dumps(MOCK_PRESETS))
        return
    if "/v1/agent-profiles" in url or "/v1/agents" in url or "/v1/navigation/agents" in url:
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "agents": MOCK_AGENTS, "profiles": MOCK_AGENTS}))
        return
    if "/v1/models" in url:
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "active": "claude-sonnet-4-6", "models": [{"id": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6", "provider": "anthropic", "chat_capable": True, "is_cloud": True}]}))
        return
    if "/v1/events" in url:
        route.abort()
        return
    if "/v1/" in url:
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))
        return
        route.abort()


def open_group_room(page, safe: dict, viewport_id: str, failures: list[str]) -> None:
    grp_item = page.locator(".nx-rail >> text=Duo UI Architecture War Room").first
    if not (grp_item.count() > 0 and grp_item.is_visible()):
        openers = page.locator("button[aria-label='Open chat list'], button.nx-open-rail")
        for i in range(openers.count()):
            opener = openers.nth(i)
            if opener.is_visible():
                opener.click(timeout=2000)
                page.wait_for_timeout(350)
                rail_m = page.evaluate(MEASURE_JS, safe)
                if rail_m["hOverflowDoc"] > 0 or rail_m["hOverflowBody"] > 0:
                    failures.append(f"[G8] {viewport_id}: rail drawer caused horizontal overflow {rail_m['hOverflowDoc']}/{rail_m['hOverflowBody']}")
                break
    if grp_item.count() == 0 or not grp_item.is_visible():
        grp_item = page.get_by_text("Duo UI Architecture War Room", exact=True).filter(visible=True).first
    if grp_item.count() > 0 and grp_item.is_visible():
        grp_item.click(timeout=2000)
        page.wait_for_timeout(450)



def check_new_chat(browser, base_url, failures):
    """A plain resize on focus must leave room for the draft on a folded cover."""
    page = browser.new_page(viewport={"width": 1440, "height": 900}, is_mobile=True, has_touch=True)
    page.route("**/*", lambda route: handle_route(route, route.request, base_url))
    page.route("**/health", lambda route: route.fulfill(json={"ok": True, "status": "ok"}))
    page.route("**/v1/sessions**", lambda route: route.fulfill(json={"ok": True, "sessions": [], "groups": []}))
    page.route_web_socket("**/v1/rpc/ws*", lambda ws: ws.on_message(
        lambda raw: ws.send(json.dumps({"jsonrpc": "2.0", "id": json.loads(raw).get("id"), "result": {"ok": True}}))
    ))
    try:
        page.goto(base_url + "/?welcome#/chat", wait_until="domcontentloaded")
        page.locator("#nx-flight").wait_for(state="detached", timeout=5000)
        greeting = page.locator(".nx-chat-start").first
        greeting.wait_for(timeout=6000)
        box = page.locator(".nx-chat-input:visible").first
        for w, h, visible in [(293, 427, 193), (440, 640, 289)]:
            page.set_viewport_size({"width": w, "height": h})
            page.wait_for_function("w => innerWidth === w && !document.querySelector('.jg-shell[data-keyboard-open=true]')", arg=w, timeout=3000)
            box.fill("First line\nSecond line", timeout=5000)
            page.set_viewport_size({"width": w, "height": visible})
            page.keyboard.type("!")
            page.locator('.jg-shell[data-keyboard-open="true"]').wait_for(timeout=3000)
            page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")
            issues = box.evaluate("""input => {
              const errors = [];
              const panel = input.closest('.nx-chat-main');
              const dock = panel.querySelector('.nx-chat-composer').getBoundingClientRect();
              const welcome = panel.querySelector('.nx-chat-start')?.getBoundingClientRect();
              if (welcome && welcome.bottom > dock.top+1) errors.push('greeting overlaps draft');
              const r = input.getBoundingClientRect();
              if (document.elementFromPoint(r.x+r.width/2, r.y+r.height/2) !== input) errors.push('draft covered');
              if (dock.top < 0 || dock.bottom > innerHeight+1) errors.push('composer clipped');
              if (input.scrollHeight > input.clientHeight+1) errors.push('two-line draft clipped');
              if (document.activeElement !== input) errors.push('lost focus');
              return errors;
            }""")
            if issues:
                failures.append(f"[New chat] {w}x{visible}: {issues}")
            page.set_viewport_size({"width": w, "height": h})
            greeting.wait_for(timeout=3000)
            if box.input_value() != "First line\nSecond line!":
                failures.append(f"[New chat] {w}x{h}: lost draft")
        check_mobile_panels(page, failures)
    finally:
        page.close()


def check_mobile_panels(page, failures: list[str]) -> None:
    """Exercise the open states. A clipped child need not cause document overflow."""
    page.set_default_timeout(4500)

    def resize(width, height, right):
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("""right => {
          const root = document.documentElement;
          root.dataset.jaegerHost = 'ios';
          root.style.setProperty('--jaeger-native-safe-area-right', right + 'px');
          root.style.setProperty('--jaeger-status-trailing', right + 'px');
          root.style.setProperty('--jaeger-status-island-bottom', right ? '142px' : '0px');
          window.dispatchEvent(new Event('resize'));
        }""", right)
        page.wait_for_function("w => innerWidth === w && !document.querySelector('.jg-shell[data-keyboard-open=true]')",
                               arg=width)

    def contained(selector, label):
        popup = page.locator(selector + ":visible").first
        popup.wait_for()
        errors = popup.evaluate("""async el => {
          // A keyboard event updates the shell first. Measure after ResizeObserver
          // has delivered the pane geometry and WebKit has painted the menu.
          await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
          await Promise.all(el.getAnimations().map(a => a.finished));
          const pane = document.querySelector('.nx-chat-input').closest('.nx-chat-main').getBoundingClientRect();
          const r = el.getBoundingClientRect();
          const errors = [];
          if (r.left < pane.left-1 || r.right > pane.right+1) errors.push('outside chat width');
          if (r.top < pane.top-1 || r.bottom > pane.bottom+1) errors.push(['outside chat height', r.top, r.bottom, pane.top, pane.bottom]);
          if (el.scrollWidth > el.clientWidth+1) errors.push('horizontal scroll');
          return errors;
        }""")
        if errors:
            failures.append(f"[Mobile menus] {label}: {errors}")

    for width, height, inset in [(293, 427, 56), (440, 640, 80), (466, 678, 86), (402, 874, 0), (678, 466, 52)]:
        resize(width, height, inset)
        title = page.locator(".nx-cover-title-btn:visible").first
        title.click()
        for key in ("host", "folder", "branch"):
            pill = page.locator(f".nx-cover-ws-sheet .nx-wt-pill-{key}")
            pill.click()
            contained(".nx-wt-popover", f"{width} {key}")
            if key == "folder":
                field = page.locator(".nx-wt-popover input").first
                if field.evaluate("el => el === document.activeElement"):
                    failures.append(f"[Mobile menus] {width} folder forced keyboard")
                if width in (466, 678):
                    field.focus()
                    page.evaluate("""h => window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard',
                      {detail:{height:h,visible:true}}))""", height - (168 if width == 678 else 306))
                    page.locator('.jg-shell[data-keyboard-open=true]').wait_for()
                    contained(".nx-wt-popover", f"{width} folder keyboard")
                    if not field.evaluate("""el => el.getBoundingClientRect().bottom <=
                      document.querySelector('.jg-shell').getBoundingClientRect().bottom + 1"""):
                        failures.append(f"[Mobile menus] {width} folder field obscured")
                    field.blur()
                    page.evaluate("""() => window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard',
                      {detail:{height:0,visible:false}}))""")
                    page.locator('.jg-shell[data-keyboard-open=true]').wait_for(state="detached")
            if key == "host" and page.locator(".nx-wt-popover").get_by_text("Reveal in Finder").count():
                failures.append("[Mobile menus] Finder action offered on iOS")
            pill.click()
        title.click()
        page.locator('.jg-cover-rail [aria-label="Workspace and session options"]:visible').first.click()
        page.get_by_role("button", name="Change chat model").click()
        contained('.nb-popup[data-kind="models"]', f"{width} rail models")
        page.keyboard.press("Escape")
        page.locator(".nx-chat-composer-add:visible").first.click()
        contained(".nb-popup", f"{width} options")
        page.locator(".nb-popup button").filter(has_text="Model ·").click()
        contained(".nb-popup", f"{width} models")
        if width == 678 and not page.locator(".mp-pick").first.evaluate("""el => {
          const r = el.getBoundingClientRect();
          return [r.top + 2, r.bottom - 2].every(y =>
            el.contains(document.elementFromPoint(r.left + r.width / 2, y)));
        }"""):
            failures.append("[Mobile menus] landscape model row clipped")
        search = page.get_by_label("Search models", exact=True)
        if search.evaluate("el => el === document.activeElement"):
            failures.append(f"[Mobile menus] {width} opened keyboard before a search")
        search.fill("Claude")
        page.evaluate("""height => window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard',
          {detail:{height,visible:true}}))""", round(height * .53))
        page.locator('.jg-shell[data-keyboard-open=true]').wait_for()
        contained(".nb-popup", f"{width} search")
        page.locator(".mp-pick").first.click(trial=True)
        page.keyboard.press("Escape")
        page.evaluate("""() => window.dispatchEvent(new CustomEvent('jaeger:ios-keyboard',
          {detail:{height:0,visible:false}}))""")

    for width, height, inset in [(932, 655, 86), (655, 932, 86), (744, 1133, 0), (1133, 744, 0)]:
        resize(width, height, inset)
        expand = page.get_by_label("Expand sidebar", exact=True)
        if expand.is_visible():
            expand.click()
        close = page.get_by_label("Close control center", exact=True)
        if not close.is_visible():
            page.get_by_label("Control Center", exact=True).first.click()
        close.wait_for()
        for label in ("Home", "Extensions", "Settings", "Chats"):
            page.locator(f'.jg-sidebar button[aria-label="{label}"]').click(trial=True)
        if width < 760:
            page.get_by_label("Show right sidebar", exact=True).click()
            drawer = page.locator("dialog.nx-agent-dialog")
            drawer.wait_for()
            if drawer.evaluate("""el => {
              const avatar = el.querySelector('.nx-agent-photo');
              const actions = el.querySelector('.nx-panel-tools');
              return avatar.width > 100 || el.scrollWidth > el.clientWidth + 1 ||
                     !actions || [...actions.children].some(button => button.clientHeight < 40);
            }"""):
                failures.append(f"[Agent drawer] {width} oversized image, overflow or cramped controls")
            drawer.get_by_label("Close agent details").click()
    print("Mobile menu, keyboard, navigation and agent drawer checks finished")


def check_panel_controls(browser, base_url: str, failures: list[str]) -> None:
    """Measure before focus can silently scroll the whole panel into view."""
    page = browser.new_page(viewport={"width": 1344, "height": 918})
    page.route("**/*", lambda route: handle_route(route, route.request, base_url))
    try:
        page.goto(base_url + "/#/chat", wait_until="domcontentloaded")
        toggle = page.locator("button.nx-side-toggle:visible").first
        toggle.wait_for(timeout=5000)
        if toggle.get_attribute("aria-pressed") != "true":
            toggle.click(timeout=2000)
        bar = page.locator(".jg-wb-group-bar:visible").first
        bar.wait_for(timeout=3000)
        for width in (390, 344, 540):
            page.set_viewport_size({"width": width, "height": 844})
            page.get_by_role("button", name="Close right sidebar").wait_for(timeout=3000)
            page.wait_for_function(
                "w => document.querySelector('.jg-wb-group-bar')?.clientWidth < w", arg=width, timeout=3000,
            )
            overflow = bar.evaluate("(el) => el.scrollWidth - el.clientWidth")
            if overflow > 1:
                failures.append(f"[Toolbar] {width}px drawer clips panel controls by {overflow}px")
    finally:
        page.close()


REPORT: list[dict] = []


def check_cover_keyboard(page, vp: dict, failures: list[str]) -> None:
    """Exercise the native bridge and visual viewport separately and together."""
    # Keep G1-G8 offline. Reconnect on a fresh page for editable composer checks.
    def connected(ws):
        def reply(message):
            request = json.loads(message)
            if "id" in request:
                result = {"ok": True}
                if request.get("method") == "session.resume":
                    result["handle"] = {"session_id": request["params"]["session_id"], "execution_state": "idle"}
                    result["messages"] = [
                        {"id": i, "role": "assistant", "content": f"Sample room message {i}"} for i in range(1, 13)
                    ]
                ws.send(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}))
        ws.on_message(reply)

    page.route("**/health", lambda route: route.fulfill(json={"ok": True, "status": "ok"}))
    page.route_web_socket("**/v1/rpc/ws*", connected)
    page.reload(wait_until="domcontentloaded")
    page.locator(".nx-group-bar:visible").first.wait_for(timeout=5000)
    page.get_by_text("Sample room message 12", exact=True).first.wait_for(timeout=5000)
    w, h = vp["w"], vp["h"]
    kb = 190 if vp.get("isShortLandscape") else vp.get("keyboard", 327)
    box = page.locator(".nx-chat-input:visible").first
    draft = "Cover draft\nA question long enough to wrap onto a second line\nThree\nFour\nLast line"
    rail = page.locator(".jg-cover-rail:visible").first
    initial_side = rail.evaluate("el => el.getBoundingClientRect().left < innerWidth / 2")
    box.fill(draft, timeout=5000)
    box.press("End")
    for label, layout, visual, top, native in [
        ("overlay", h, h, 0, kb),
        ("both", h, h - kb, 0, kb),
        ("pan", h, h - kb - 25, 85, 0),
        ("full-pan", h, h - kb, kb, kb),
        ("resize", h - kb, h - kb, 0, kb),
        ("web", h - kb, h - kb, 0, 0),
        ("closed", h, h, 0, 0),
    ]:
        page.set_viewport_size({"width": w, "height": layout})
        page.evaluate("""([visual,top,native]) => {
          const vv = window.visualViewport;
          Object.defineProperty(vv, "height", {value:visual, configurable:true});
          Object.defineProperty(vv, "offsetTop", {value:top, configurable:true});
          window.dispatchEvent(new CustomEvent("jaeger:ios-keyboard", {detail:{height:native,visible:!!native}}));
          vv.dispatchEvent(new Event("resize"));
          vv.dispatchEvent(new Event("scroll"));
        }""", [visual, top, native])
        if label == "both" and vp["safe"].get("ios"):
            # Recreate the late document scroll separately from visual viewport pan.
            page.evaluate("""() => {
              document.documentElement.style.minHeight = (innerHeight + 120) + 'px';
              window.scrollTo(0, 90);
              if (scrollY < 1) throw Error("document pan fixture did not scroll");
            }""")
            page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
            if page.evaluate("window.scrollY"):
                failures.append(f"[G9] {vp['id']} document still needs manual realignment")
            page.evaluate("document.documentElement.style.removeProperty('min-height')")
        box.press("x")
        draft += "x"
        page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")
        height = h - kb if label == "overlay" else visual
        errors = box.evaluate("""(input, [top,height,draft]) => {
          const errors = [];
          const chat = input.closest('.nx-chat');
          const shell = input.closest('.jg-shell').getBoundingClientRect();
          if (Math.abs(shell.top-top)>1 || Math.abs(shell.height-height)>1)
            errors.push('shell '+shell.top+' / '+shell.height);
          for (const key of ['.nx-chat-transcript','.nx-chat-composer','.nx-chat-input','.nx-chat-send']) {
            const rect = chat.querySelector(key)?.getBoundingClientRect();
            if (!rect || rect.top < top-1 || rect.bottom > top+height+1 || rect.height < 28 ||
                rect.left < -1 || rect.right > innerWidth+1)
              errors.push(key+' '+JSON.stringify(rect));
          }
          const transcript = chat.querySelector('.nx-chat-transcript').getBoundingClientRect();
          const composer = chat.querySelector('.nx-chat-composer').getBoundingClientRect();
          if (transcript.bottom > composer.top+1) errors.push('composer overlaps history');
          if (input.value !== draft || document.activeElement !== input || input.selectionStart !== draft.length)
            errors.push('lost draft, selection or focus');
          if (input.scrollHeight-input.clientHeight-input.scrollTop>1) errors.push('last line hidden');
          return errors;
        }""", [top, height, draft])
        if rail.evaluate("el => el.getBoundingClientRect().left < innerWidth / 2") != initial_side:
            errors.append("navigation changed sides")
        if errors:
            failures.append(f"[G9] {vp['id']} {label}: {', '.join(errors)}")
    if page.locator('html[data-typing-short]').count():
        failures.append(f"[G9] {vp['id']} kept short typing mode after dismissal")
    box.fill("")
    box.blur()
    page.evaluate("delete visualViewport.height; delete visualViewport.offsetTop; window.dispatchEvent(new Event('resize'))")


def run_audit(dist_dir: Path, screenshots_dir: Path | None) -> list[str]:
    if not (dist_dir / "index.html").exists():
        raise FileNotFoundError(f"Built Nexus UI not found at {dist_dir}")
    if screenshots_dir:
        screenshots_dir.mkdir(parents=True, exist_ok=True)

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(dist_dir)))
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    Thread(target=server.serve_forever, daemon=True).start()

    failures: list[str] = []
    REPORT.clear()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            check_new_chat(browser, base_url, failures)
            for vp in VIEWPORTS:
                ctx = browser.new_context(viewport={"width": vp["w"], "height": vp["h"]}, device_scale_factor=2)
                page = ctx.new_page()
                page_errors: list[str] = []
                page.on("pageerror", lambda e, errors=page_errors: errors.append(str(e)))
                page.route("**/*", lambda r, req=None, bu=base_url: handle_route(r, req, bu))
                start_failure = len(failures)
                safe = vp["safe"]
                page.add_init_script(
                    "window.__duoSafe = " + json.dumps(safe) + ";\n"
                    + """
document.addEventListener("DOMContentLoaded", () => {
  const r = document.documentElement;
  const s = window.__duoSafe;
  if (s.ios) r.dataset.jaegerHost = "ios";
  r.style.setProperty("--jaeger-native-safe-area-top", s.top + "px");
  r.style.setProperty("--jaeger-native-safe-area-right", s.right + "px");
  r.style.setProperty("--jaeger-native-safe-area-bottom", s.bottom + "px");
  r.style.setProperty("--jaeger-native-safe-area-left", s.left + "px");
  r.style.setProperty("--safe-top", s.top + "px");
  r.style.setProperty("--safe-right", s.right + "px");
  r.style.setProperty("--safe-bottom", s.bottom + "px");
  r.style.setProperty("--safe-left", s.left + "px");
  if (s.trailing) r.style.setProperty("--jaeger-status-trailing", s.trailing + "px");
  if (s.islandBottom) r.style.setProperty("--jaeger-status-island-bottom", s.islandBottom + "px");
  setTimeout(() => window.dispatchEvent(new Event("jaeger:ios-scene")), 100);
});
"""
                )
                page.goto(base_url + "/#/chat", wait_until="domcontentloaded")
                page.wait_for_timeout(900)
                page.evaluate("window.dispatchEvent(new Event('jaeger:ios-scene'))")
                page.wait_for_timeout(200)

                rail_btn = page.locator(".jg-cover-rail button[aria-label='Agents and Group chats']").first
                if rail_btn.count() > 0 and rail_btn.is_visible():
                    rail_btn.click(timeout=2000)
                    page.wait_for_timeout(350)
                    rail_m = page.evaluate(MEASURE_JS, safe)
                    if rail_m["hOverflowDoc"] > 0 or rail_m["hOverflowBody"] > 0:
                        failures.append(f"[G8] {vp['id']}: rail drawer caused horizontal overflow {rail_m['hOverflowDoc']}/{rail_m['hOverflowBody']}")

                open_group_room(page, safe, vp["id"], failures)

                m = page.evaluate(MEASURE_JS, safe)
                if screenshots_dir:
                    page.screenshot(path=str(screenshots_dir / f"{vp['id']}-group.png"))

                if m["hOverflowDoc"] > 0 or m["hOverflowBody"] > 0:
                    failures.append(f"[G1] {vp['id']}: horizontal overflow doc={m['hOverflowDoc']} body={m['hOverflowBody']}")
                if m["islandEdge"] != vp["expectEdge"]:
                    failures.append(f"[G2] {vp['id']}: expected islandEdge={vp['expectEdge']}, got {m['islandEdge']}")
                if vp.get("isCoverPortrait"):
                    for btn in m["coverBtns"]:
                        if btn["t"] < m["islandClearTop"] - 1:
                            failures.append(f"[G3] {vp['id']}: cover rail button '{btn['label']}' top={btn['t']} < islandClearTop={m['islandClearTop']}")
                        if btn["b"] > vp["h"] - safe["bottom"] + 1:
                            failures.append(f"[G3] {vp['id']}: cover rail button '{btn['label']}' bottom={btn['b']} > safeBottomLimit={vp['h'] - safe['bottom']}")
                if not m["sendBtn"] or m["sendBtn"]["r"] > vp["w"] + 1 or m["sendBtn"]["b"] > vp["h"] + 1:
                    failures.append(f"[G4] {vp['id']}: send button clipped or missing: {m['sendBtn']}")
                if vp.get("isCoverPortrait") and m["input"] and m["composer"] and m["composer"]["w"] > 0:
                    ratio = m["input"]["w"] / m["composer"]["w"]
                    if ratio < 0.59:
                        failures.append(f"[G4] {vp['id']}: cover portrait typing width ratio {ratio:.2f} < 0.60")
                if m["clipped"]:
                    failures.append(f"[G5] {vp['id']}: {len(m['clipped'])} interactive element(s) clipped: {m['clipped'][:3]}")
                if not m["groupBar"]:
                    failures.append(f"[G6] {vp['id']}: group room did not open; .nx-group-bar is missing")
                if m["groupBar"]:
                    if m["groupBar"]["sw"] > m["groupBar"]["cw"] + 1:
                        failures.append(f"[G6] {vp['id']}: .nx-group-bar overflows horizontally ({m['groupBar']['sw']} > {m['groupBar']['cw']})")
                    if vp.get("isShortLandscape") and m["groupBar"]["h"] > 64:
                        failures.append(f"[G6] {vp['id']}: .nx-group-bar height {m['groupBar']['h']}px > 64px in short landscape ({vp['w']}x{vp['h']})")
                    if vp.get("isShortLandscape") and (not m["transcript"] or m["transcript"]["h"] < 150):
                        height = m["transcript"]["h"] if m["transcript"] else None
                        failures.append(f"[G6] {vp['id']}: transcript height {height}px < 150px in short landscape ({vp['w']}x{vp['h']})")

                settings_btn = page.locator(".nx-group-bar button[aria-label='Open group settings'], .nx-group-bar button:has-text('Settings'), button[aria-label='Group settings']").first
                if settings_btn.count() > 0 and settings_btn.is_visible():
                    settings_btn.click(timeout=2000)
                    page.wait_for_timeout(300)
                    dm = page.evaluate(MEASURE_JS, safe)
                    if screenshots_dir:
                        page.screenshot(path=str(screenshots_dir / f"{vp['id']}-group-drawer.png"))
                    if dm["drawerOverflow"] > 1:
                        failures.append(f"[G7] {vp['id']}: .nx-group-drawer-body horizontal overflow={dm['drawerOverflow']}px")
                    if dm["clipped"]:
                        failures.append(f"[G7] {vp['id']}: {len(dm['clipped'])} drawer control(s) clipped: {dm['clipped'][:3]}")
                    if dm["safeViolations"]:
                        failures.append(f"[G7] {vp['id']}: {len(dm['safeViolations'])} Group Settings drawer safe-area violation(s): {dm['safeViolations'][:3]}")
                    if not dm["groupDrawer"]:
                        failures.append(f"[G7] {vp['id']}: Group Settings drawer is missing")
                else:
                    failures.append(f"[G7] {vp['id']}: Group Settings drawer could not be opened")

                if vp["id"].startswith("duo-cover-"):
                    check_cover_keyboard(page, vp, failures)
                if page_errors:
                    failures.append(f"[RUNTIME] {vp['id']}: page errors: {page_errors[:2]}")
                ctx.close()
                checks = {f"G{i}": "PASS" for i in range(1, 9)}
                if vp["id"].startswith("duo-cover-"):
                    checks["G9"] = "PASS"
                for failure in failures[start_failure:]:
                    match = re.match(r"\[(G[1-9]|RUNTIME)\]", failure)
                    if match and match.group(1) in checks:
                        checks[match.group(1)] = "FAIL"
                row = {
                    "id": vp["id"], "width": vp["w"], "height": vp["h"], "checks": checks,
                    "groupBarHeight": m["groupBar"]["h"] if m["groupBar"] else None,
                    "transcriptHeight": m["transcript"]["h"] if m["transcript"] else None,
                    "failures": failures[start_failure:],
                }
                REPORT.append(row)
                print(f"{vp['id']} ({vp['w']}x{vp['h']}): " + " ".join(f"{k}={v}" for k, v in checks.items())
                      + f" | group bar={row['groupBarHeight']}px transcript={row['transcriptHeight']}px", flush=True)
            check_panel_controls(browser, base_url, failures)
            browser.close()
    finally:
        server.shutdown()
    return failures


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dist", type=Path, default=Path(__file__).resolve().parent.parent / "dist")
    ap.add_argument("--screenshots", type=Path, default=None)
    ap.add_argument("--json", type=Path, default=None, help="Write per-viewport G1-G9 results as JSON")
    args = ap.parse_args()
    failures = run_audit(args.dist.resolve(), args.screenshots.resolve() if args.screenshots else None)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({"results": REPORT, "failures": failures}, indent=2) + "\n")
    if failures:
        print(f"DUO CONTAINMENT CHECK: FAIL ({len(failures)} violation(s))")
        for f in failures:
            print("  -", f)
        return 1
    print(f"DUO CONTAINMENT CHECK: PASS ({len(VIEWPORTS)} viewports verified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
