#!/usr/bin/env python3
"""
Live Playwright UI Parity, Hover-Reveal, Menu, Animation & Layout Overlap Crawler.
Runs headless Chromium against any target URL (Jaeger Nexus, isolated preview, or
read-only local Hermes URL) across desktop/laptop/tablet/phone viewports.
"""
import argparse
import json
import os
import sys
from playwright.sync_api import sync_playwright


def parse_viewports(raw: str):
    out = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        w, h = part.lower().split("x")
        out.append((int(w), int(h)))
    return out


def audit_viewport(page, w: int, h: int, out_dir: str, tag: str):
    errors = []
    page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    page.on("console", lambda msg: errors.append(f"console.error: {msg.text}") if msg.type == "error" else None)

    page.set_viewport_size({"width": w, "height": h})
    # If testing our preview sandbox with data-frame buttons, sync frame selector automatically
    if w <= 430:
        btn = page.locator('[data-set-frame="phone"]')
        if btn.count() > 0:
            btn.first.click()
    elif w <= 860:
        btn = page.locator('[data-set-frame="tablet"]')
        if btn.count() > 0:
            btn.first.click()
    else:
        btn = page.locator('[data-set-frame="desktop"]')
        if btn.count() > 0:
            btn.first.click()
    page.wait_for_timeout(240)

    # 1. Layout geometry, overflow, crushed inputs, overlap & a11y audit
    geom = page.evaluate("""() => {
      const visible = (el) => {
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      };
      const overlaps = [];
      const overflows = [];
      const crushed = [];
      const unnamedControls = [];

      // Check major containers for horizontal overflow or 0px crush
      for (const sel of ['.chat-stage', '.composer-lens', '.plan-dock', '.right-col', '.chats-col', '.mobile-capsule', '.status-bar', 'main', 'aside']) {
        for (const el of document.querySelectorAll(sel)) {
          const cs = getComputedStyle(el);
          if (cs.display === 'none') continue;
          const r = el.getBoundingClientRect();
          if (r.width === 0 && r.height > 0) {
            crushed.push({ sel, width: 0, height: Math.round(r.height) });
          }
          if (el.scrollWidth > el.clientWidth + 3 && cs.overflowX !== 'auto' && cs.overflowX !== 'scroll') {
            overflows.push({ sel, scrollW: el.scrollWidth, clientW: el.clientWidth });
          }
        }
      }

      // Check visible text inputs aren't squished below 100px
      for (const inp of document.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]), textarea')) {
        if (!visible(inp)) continue;
        const r = inp.getBoundingClientRect();
        if (r.width < 100) {
          crushed.push({ sel: inp.id ? '#' + inp.id : inp.className || 'input', width: Math.round(r.width), height: Math.round(r.height) });
        }
      }

      // Check key floating chrome pairs for vertical overlap (e.g. composer vs mobile capsule)
      const pairs = [
        ['.composer-lens', '.mobile-capsule'],
        ['.plan-dock', '.composer-lens'],
      ];
      for (const [aSel, bSel] of pairs) {
        const a = document.querySelector(aSel);
        const b = document.querySelector(bSel);
        if (a && b && visible(a) && visible(b)) {
          const ra = a.getBoundingClientRect();
          const rb = b.getBoundingClientRect();
          const ix = Math.max(0, Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left));
          const iy = Math.max(0, Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top));
          if (ix > 2 && iy > 2) {
            overlaps.push({ a: aSel, b: bSel, overlapX: Math.round(ix), overlapY: Math.round(iy) });
          }
        }
      }

      // Check accessible names on visible buttons
      for (const btn of document.querySelectorAll('button, [role="button"]')) {
        if (!visible(btn)) continue;
        const name = (btn.getAttribute('aria-label') || btn.getAttribute('title') || btn.innerText || '').trim();
        if (!name) {
          unnamedControls.push({ tag: btn.tagName, cls: btn.className, id: btn.id });
        }
      }

      // Count animations & transitions present
      const activeAnimations = document.getAnimations ? document.getAnimations().length : 0;
      return { overlaps, overflows, crushed, unnamedControls, activeAnimations };
    }""")

    # 2. Hover-reveal discovery (desktop / tablet only where hover exists)
    hover_reveals = []
    if w >= 1024:
        hover_selectors = [".machine-head", ".agent-head", ".session-row", ".nx-rail-row", ".nx-agent-card"]
        for sel in hover_selectors:
            loc = page.locator(sel)
            if loc.count() == 0:
                continue
            target = loc.first
            if not target.is_visible():
                continue
            before = target.evaluate("""(el) => [...el.querySelectorAll('button')].filter(b => {
              const cs = getComputedStyle(b);
              const r = b.getBoundingClientRect();
              return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0;
            }).map(b => (b.getAttribute('title') || b.getAttribute('aria-label') || b.innerText || '').trim())""")
            try:
                target.hover(timeout=1500)
                page.wait_for_timeout(120)
                after = target.evaluate("""(el) => [...el.querySelectorAll('button')].filter(b => {
                  const cs = getComputedStyle(b);
                  const r = b.getBoundingClientRect();
                  return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0;
                }).map(b => (b.getAttribute('title') || b.getAttribute('aria-label') || b.innerText || '').trim())""")
                revealed = [x for x in after if x not in before]
                if revealed:
                    hover_reveals.append({"selector": sel, "revealedControls": revealed})
            except Exception:
                pass
        # Reset pointer away
        page.mouse.move(4, 4)
        page.wait_for_timeout(80)

    # 3. Safe menu / popover discovery
    discovered_menus = []
    if w >= 1024:
        menu_triggers = [
            ("#btn-add-menu", "#add-menu"),
            ("#btn-layouts", "#layouts-sheet"),
            ("#btn-expand-plan", "#plan-steps"),
        ]
        for trig_sel, menu_sel in menu_triggers:
            trig = page.locator(trig_sel)
            if trig.count() == 0 or not trig.first.is_visible():
                continue
            try:
                trig.first.click(timeout=1500)
                page.wait_for_timeout(150)
                items = page.evaluate("""(sel) => {
                  const m = document.querySelector(sel);
                  if (!m) return [];
                  const cs = getComputedStyle(m);
                  if (cs.display === 'none' || cs.visibility === 'hidden') return [];
                  return [...m.querySelectorAll('button, [role="menuitem"], [role="menuitemcheckbox"]')].map(
                    b => (b.innerText || b.getAttribute('aria-label') || b.getAttribute('title') || '').trim()
                  ).filter(Boolean);
                }""", menu_sel)
                if items:
                    discovered_menus.append({"trigger": trig_sel, "container": menu_sel, "items": items})
                # Close cleanly
                trig.first.click(timeout=1500)
                page.wait_for_timeout(100)
            except Exception:
                pass

    # 4. Interactive toggle regressions (sidebar collapse width + Chats rail toggle on desktop/laptop)
    toggle_checks = []
    if w >= 1024:
        brand = page.locator("#brand-toggle")
        nav_sb = page.locator(".nav-sidebar")
        if brand.count() > 0 and nav_sb.count() > 0 and brand.first.is_visible():
            brand.first.click()
            page.wait_for_timeout(120)
            collapsed_w = nav_sb.first.evaluate("el => Math.round(el.getBoundingClientRect().width)")
            toggle_checks.append({"check": "sidebar_collapse_width", "width": collapsed_w, "ok": collapsed_w <= 72})
            if collapsed_w > 72:
                geom["overflows"].append({"sel": ".nav-sidebar[collapsed]", "scrollW": collapsed_w, "clientW": 64})
            brand.first.click()
            page.wait_for_timeout(120)

        chats_nav = page.locator('#nav-registry-root [data-nav-id="chats"]')
        chats_col = page.locator(".chats-col")
        if chats_nav.count() > 0 and chats_col.count() > 0 and chats_nav.first.is_visible():
            before_vis = chats_col.first.is_visible()
            chats_nav.first.click()
            page.wait_for_timeout(120)
            after_vis = chats_col.first.is_visible()
            toggle_checks.append({"check": "chats_tab_toggles_rail", "before": before_vis, "after": after_vis, "ok": before_vis != after_vis})
            if before_vis == after_vis:
                geom["overlaps"].append({"a": "chats_tab_click", "b": "chats_col_toggle_noop", "overlapX": 1, "overlapY": 1})
            chats_nav.first.click()
            page.wait_for_timeout(120)

    shot_path = None
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        shot_path = os.path.join(out_dir, f"crawl-{tag}-{w}x{h}.png")
        page.screenshot(path=shot_path)

    return {
        "viewport": f"{w}x{h}",
        "screenshot": shot_path,
        "errors": errors,
        "geometry": geom,
        "hoverReveals": hover_reveals,
        "discoveredMenus": discovered_menus,
        "toggleChecks": toggle_checks,
        "passed": (
            len(errors) == 0
            and len(geom["overlaps"]) == 0
            and len(geom["overflows"]) == 0
            and len(geom["crushed"]) == 0
            and len(geom["unnamedControls"]) == 0
            and all(tc["ok"] for tc in toggle_checks)
        ),
    }


def main():
    ap = argparse.ArgumentParser(description="Live Playwright UI parity, hover, menu & overlap crawler")
    ap.add_argument("--url", required=True, help="Target URL (http://... or file://...)")
    ap.add_argument("--out", default=None, help="Output directory for JSON report and screenshots")
    ap.add_argument("--viewports", default="1440x900,1280x800,780x900,392x820")
    ap.add_argument("--fail-on-defect", action="store_true")
    args = ap.parse_args()

    viewports = parse_viewports(args.viewports)
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": viewports[0][0], "height": viewports[0][1]}, device_scale_factor=2)
        page.goto(args.url, wait_until="networkidle")
        for idx, (w, h) in enumerate(viewports):
            results.append(audit_viewport(page, w, h, args.out, f"v{idx + 1}"))
        browser.close()

    report = {
        "schemaVersion": 1,
        "url": args.url,
        "allPassed": all(r["passed"] for r in results),
        "results": results,
    }

    if args.out:
        os.makedirs(args.out, exist_ok=True)
        out_json = os.path.join(args.out, "live-crawl-report.json")
        with open(out_json, "w") as f:
            json.dump(report, f, indent=2)
        print(f"Wrote live crawl report to {out_json}")

    for r in results:
        g = r["geometry"]
        status = "PASS" if r["passed"] else "FAIL"
        print(
            f"[{status}] {r['viewport']}: overlaps={len(g['overlaps'])} overflows={len(g['overflows'])} "
            f"crushed={len(g['crushed'])} unnamed={len(g['unnamedControls'])} "
            f"hoverReveals={len(r['hoverReveals'])} menus={len(r['discoveredMenus'])} anims={g['activeAnimations']}"
        )

    if args.fail_on_defect and not report["allPassed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
