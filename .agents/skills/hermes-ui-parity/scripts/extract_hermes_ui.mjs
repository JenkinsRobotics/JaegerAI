#!/usr/bin/env node
/**
 * Read-only static extractor for Hermes Agent WebUI.
 * Scans dist-webapp/assets (JS + CSS) without modifying Hermes, producing a
 * structured manifest of menus, controls, hover reveals, shortcuts, and CSS animations.
 */
import fs from 'node:fs';
import path from 'node:path';

const DEFAULT_HERMES_DIST =
  '/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent/apps/desktop/dist-webapp';

const VENDOR_PREFIXES = [
  'vendor-', 'KaTeX', 'protobuf-', 'emojibase', 'mermaid', 'cytoscape',
  'elk', 'xterm', 'codemirror', 'lezer', 'shiki', 'highlight', 'marked',
];

function parseArgs(argv) {
  const args = { hermesDir: DEFAULT_HERMES_DIST, out: null };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === '--hermes-dir' && argv[i + 1]) args.hermesDir = argv[++i];
    else if (argv[i] === '--out' && argv[i + 1]) args.out = argv[++i];
  }
  return args;
}

function isVendorFile(name) {
  const low = name.toLowerCase();
  return VENDOR_PREFIXES.some((p) => low.startsWith(p.toLowerCase()));
}

function isEnglishUiLabel(str) {
  if (!str) return false;
  const s = str.trim();
  if (s.length < 2 || s.length > 84) return false;
  // Filter non-Latin scripts and Latin diacritics typical of FR/DE/ES/PT translations
  if (/[\u3000-\u9fff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff]/.test(s)) return false;
  if (/[äöüßÄÖÜéèêëàâçîïôùûüÉÈÊÀÇñáíóú¿¡]/.test(s)) return false;
  if (/\b(des|les|une|pour|avec|dans|sur|vers|afficher|masquer|monter|descendre|fijar|desfijar|ocultar|mostrar|nuevo|nueva|ver y|abrir la|cuando el|ausblenden|einblenden|neuer|neues|abzweigen|anheften|anpinnen|verschieben|loschen|rechner|acciones|aktionen|apariencia|apparence|aussehen|nach oben|nach unten)\b/i.test(s)) {
    return false;
  }
  if (/^https?:\/\/|^\/[a-z0-9/_-]+$|^#[0-9a-f]{3,8}$|^data:/i.test(s)) return false;
  // Filter CSS utility classes, icon slugs, and ARIA attribute names (e.g. "aria-hidden", "settings-gear", "shrink-0 text-(--ui)")
  if (/^[a-z0-9_-]+$/.test(s)) return false;
  if (/text-\(--|shrink-0|bg-\(--|border-\(--/.test(s)) return false;
  if (/^\$\{|^[{}[\]()]+$/.test(s)) return false;
  return /^[A-Z0-9]/.test(s);
}

function isStatusMessageNotMenu(str) {
  return /^(failed to |could not |everything here |no |waiting for |removes this |runs on |your sandbox |.* exported$|.* deleted$|.* pinned$)/i.test(
    str.trim(),
  );
}

function categorizeAnimation(name) {
  const n = name.toLowerCase();
  if (/spin|rotat|pulse|shimmer|load|progress|glyph/.test(n)) return 'loading_and_status';
  if (/hover|marquee|caret|disclosure|flash/.test(n)) return 'hover_and_feedback';
  if (/stream|decode|cursor|code-card/.test(n)) return 'streaming';
  if (/sheet|toast|scrim|modal|pop|fade|jump|slide|enter|out|in$/.test(n)) return 'overlay_and_motion';
  if (/pet|egg|starmap/.test(n)) return 'companion_pet';
  return 'other';
}

function extractBalancedBlock(text, openBraceIdx) {
  let depth = 0;
  for (let i = openBraceIdx; i < text.length; i++) {
    const ch = text[i];
    if (ch === '{') depth++;
    else if (ch === '}') {
      depth--;
      if (depth === 0) return text.slice(openBraceIdx, i + 1);
    }
  }
  return '';
}

function extractCss(assetsDir) {
  const cssFiles = fs.readdirSync(assetsDir).filter((f) => f.endsWith('.css')).sort();
  const keyframesMap = new Map();
  const hoverReveals = [];
  const transitions = new Map();
  const hoverRuleCountByFile = {};

  for (const file of cssFiles) {
    const css = fs.readFileSync(path.join(assetsDir, file), 'utf8');

    // 1. @keyframes
    const kfRe = /@keyframes\s+([a-zA-Z0-9_-]+)\s*\{/g;
    let m;
    while ((m = kfRe.exec(css)) !== null) {
      const name = m[1];
      const braceIdx = m.index + m[0].length - 1;
      const body = extractBalancedBlock(css, braceIdx);
      if (!keyframesMap.has(name)) {
        keyframesMap.set(name, {
          name,
          file,
          category: categorizeAnimation(name),
          bodyPreview: body.slice(0, 260),
          usageCount: 0,
          usedBySelectors: [],
        });
      }
    }

    // 2. Rules: hover reveals, transitions, animation usages
    let hoverCount = 0;
    const ruleRe = /([^{}@;][^{}]*)\{([^{}]+)\}/g;
    while ((m = ruleRe.exec(css)) !== null) {
      const selector = m[1].trim().replace(/\s+/g, ' ');
      const decls = m[2].trim();
      if (!selector || selector.startsWith('from') || selector.startsWith('to') || /^\d+%/.test(selector)) continue;

      // Track animation usages
      const animMatch = decls.match(/animation(?:-name)?\s*:\s*([^;]+)/);
      if (animMatch) {
        for (const [kfName, info] of keyframesMap.entries()) {
          if (new RegExp(`\\b${kfName}\\b`).test(animMatch[1])) {
            info.usageCount++;
            if (info.usedBySelectors.length < 5) info.usedBySelectors.push(selector.slice(0, 120));
          }
        }
      }

      // Track hover / focus-within / data-state reveals
      const isInteractiveState = /:hover\b|:focus-within\b|\[data-state=|\[aria-expanded=|\[data-open=/.test(selector);
      if (isInteractiveState) {
        if (/:hover\b/.test(selector)) hoverCount++;
        const revealsElement =
          /(opacity\s*:\s*(1|0?\.[5-9])|visibility\s*:\s*visible|display\s*:\s*(flex|inline-flex|grid|block)|pointer-events\s*:\s*auto|transform\s*:)/.test(
            decls,
          );
        if (revealsElement && !selector.includes('.cm-') && !selector.includes('.katex')) {
          hoverReveals.push({
            selector: selector.slice(0, 160),
            file,
            properties: decls.slice(0, 200),
          });
        }
      }

      // Track distinct transition curves/durations
      const trMatch = decls.match(/transition\s*:\s*([^;]+)/);
      if (trMatch && !selector.includes('.cm-') && !selector.includes('.katex')) {
        const val = trMatch[1].trim();
        const key = val.slice(0, 80);
        if (!transitions.has(key)) {
          transitions.set(key, { value: val, count: 1, sampleSelector: selector.slice(0, 120), file });
        } else {
          transitions.get(key).count++;
        }
      }
    }
    hoverRuleCountByFile[file] = hoverCount;
  }

  return {
    cssFileCount: cssFiles.length,
    keyframes: [...keyframesMap.values()].sort((a, b) => a.name.localeCompare(b.name)),
    hoverRevealCount: hoverReveals.length,
    hoverReveals: hoverReveals.slice(0, 250),
    topTransitions: [...transitions.values()].sort((a, b) => b.count - a.count).slice(0, 40),
    hoverRuleCountByFile,
  };
}

function classifyUiDomain(file, contextSnippet, keyName, label) {
  const hay = `${file} ${keyName || ''} ${label} ${contextSnippet}`.toLowerCase();
  if (/hide from chat list|view and manage agent|export agent|move to section|auto-open screen|activity notifications|agent-menu|hidden-agent|fleet-roster|new project|new window|pin to top|open recent session|open in new tab/.test(hay)) {
    return 'agent_menu_and_rail';
  }
  if (/session|branch|rename|unpin|pin chat|delete chat|archive/.test(hay)) return 'session_menu';
  if (/layout|split|pane|terminal deck|quad|focus|simple|advanced|open in this panel/.test(hay)) return 'workbench_and_layouts';
  if (/routine|schedule|cron|run now|pause/.test(hay)) return 'routines';
  if (/library|artifact|collection/.test(hay)) return 'library';
  if (/inbox|notification|unread|mark read/.test(hay)) return 'inbox_and_notifications';
  if (/setting|appearance|sidebar view|compact|extra compact|theme|account|model|provider/.test(hay)) return 'settings';
  if (/connection|mcp|oauth|messaging|whatsapp|telegram|discord|slack/.test(hay)) return 'connections';
  if (/market|plugin|skill/.test(hay)) return 'market';
  if (/screen|sandbox|desktop|terminal|browser/.test(hay)) return 'screen_and_tools';
  if (/composer|attach|voice|microphone|send|stop|scroll|jump/.test(hay)) return 'chat_composer';
  return 'general_ui';
}

function extractJs(assetsDir) {
  const jsFiles = fs.readdirSync(assetsDir).filter((f) => f.endsWith('.js') && !isVendorFile(f)).sort();

  const menuItems = new Map();
  const checkboxItems = new Map();
  const ariaControls = new Map();
  const shortcuts = new Map();
  const copyCatalog = new Map();

  function addItem(map, label, entry) {
    const clean = label.trim().replace(/\s+/g, ' ');
    if (!isEnglishUiLabel(clean)) return;
    const norm = clean.toLowerCase();
    if (!map.has(norm)) {
      map.set(norm, { label: clean, ...entry, occurrences: 1 });
    } else {
      map.get(norm).occurrences++;
    }
  }

  for (const file of jsFiles) {
    const code = fs.readFileSync(path.join(assetsDir, file), 'utf8');
    if (code.length < 100) continue;

    // 1. Direct Radix / Menu items: CheckboxItem, SubTrigger, Item with children string/backtick
    const checkboxRe = /CheckboxItem,\s*\{[^}]{0,350}?children\s*:\s*(?:[`"'])([^`"'\n]{2,80})[`"']/g;
    let m;
    while ((m = checkboxRe.exec(code)) !== null) {
      const label = m[1];
      const ctx = code.slice(Math.max(0, m.index - 80), m.index + 160);
      addItem(checkboxItems, label, {
        kind: 'menuitemcheckbox',
        file,
        domain: classifyUiDomain(file, ctx, 'checkbox', label),
      });
    }

    const onSelectItemRe = /onSelect\s*:[^}]{0,260}?children\s*:\s*(?:\[[^\]]{0,220}?)?(?:[`"'])([^`"'\n]{2,72})[`"']/g;
    while ((m = onSelectItemRe.exec(code)) !== null) {
      const label = m[1];
      const ctx = code.slice(Math.max(0, m.index - 100), m.index + 180);
      addItem(menuItems, label, {
        kind: 'menuitem',
        file,
        domain: classifyUiDomain(file, ctx, 'onSelect', label),
      });
    }

    // 2. Named copy dictionary entries (key:`English Label`) in Hermes i18n/copy objects
    // Keep only the FIRST (English) occurrence per (file, key) so de/fr/es/ja/zh locale tables are ignored!
    const seenKeysInFile = new Set();
    const dictRe = /\b([a-z][a-zA-Z0-9]{1,36})\s*:\s*`([^`${}\n\\]{2,72})`/g;
    while ((m = dictRe.exec(code)) !== null) {
      const key = m[1];
      const val = m[2];
      // Focus on UI action/menu/control keys and skip raw CSS/HTML
      if (/^(className|style|href|src|id|type|name|fill|stroke|d|viewBox|xmlns|key|path)$/.test(key)) continue;
      if (/[<>={};]/.test(val)) continue;
      if (!isEnglishUiLabel(val)) continue;
      const isActionKey =
        /(menu|item|action|open|new|hide|show|pin|unpin|edit|delete|remove|move|export|import|manage|auto|notif|toggle|copy|branch|rename|clear|reset|save|close|expand|collapse|search|filter|view|tab|window|project|section|group|screen|layout|sidebar|compact|voice|stop|retry|revert|diff|undo|redo|connect|disconnect|install|enable|disable|run|pause|resume|approve|deny|settings)/i.test(
          key,
        );
      if (isActionKey) {
        if (seenKeysInFile.has(key)) continue;
        seenKeysInFile.add(key);
        const ctx = code.slice(Math.max(0, m.index - 80), m.index + 120);
        const domain = classifyUiDomain(file, ctx, key, val);
        addItem(copyCatalog, val, { kind: 'ui_action_copy', key, file, domain });
        if (
          !isStatusMessageNotMenu(val) &&
          /menu|hide|manage|export|moveTo|moveUp|moveDown|autoOpen|newChat|pin|editMenu|openRecent|newWindow|newProject|openScreen/i.test(key)
        ) {
          addItem(menuItems, val, { kind: 'menuitem_copy', key, file, domain });
        }
      }
    }

    // 3. Explicit aria-label & title interactive controls
    const ariaRe = /(?:"aria-label"|ariaLabel|title)\s*:\s*[`"']([^`"'\n${}]{2,72})[`"']/g;
    while ((m = ariaRe.exec(code)) !== null) {
      const label = m[1];
      const ctx = code.slice(Math.max(0, m.index - 80), m.index + 120);
      addItem(ariaControls, label, {
        kind: 'aria_or_title',
        file,
        domain: classifyUiDomain(file, ctx, 'aria', label),
      });
    }

    // 4. Keyboard shortcuts (keycaps or metaKey/ctrlKey checks)
    const kbdRe = /[`"']([⌘⌃⌥⇧]+(?:[A-Z0-9\\/,.\[\]-]|Enter|Esc|Tab|Space))[`"']/g;
    while ((m = kbdRe.exec(code)) !== null) {
      const combo = m[1];
      if (!shortcuts.has(combo)) {
        shortcuts.set(combo, { shortcut: combo, file, context: code.slice(Math.max(0, m.index - 60), m.index + 80).replace(/\s+/g, ' ') });
      }
    }
  }

  // Merge all discovered interactive menu/action items
  const allMenus = new Map();
  for (const [k, v] of [...checkboxItems.entries(), ...menuItems.entries()]) {
    if (!allMenus.has(k)) allMenus.set(k, v);
  }

  return {
    jsFileCount: jsFiles.length,
    checkboxItems: [...checkboxItems.values()].sort((a, b) => a.label.localeCompare(b.label)),
    menuItems: [...allMenus.values()].sort((a, b) => a.label.localeCompare(b.label)),
    actionCopyItems: [...copyCatalog.values()].sort((a, b) => a.label.localeCompare(b.label)),
    ariaControls: [...ariaControls.values()].sort((a, b) => a.label.localeCompare(b.label)),
    shortcuts: [...shortcuts.values()].sort((a, b) => a.shortcut.localeCompare(b.shortcut)),
  };
}

export function extractHermesUi(hermesDir = DEFAULT_HERMES_DIST) {
  const assetsDir = path.join(hermesDir, 'assets');
  if (!fs.existsSync(assetsDir)) {
    throw new Error(`Hermes dist-webapp assets directory not found: ${assetsDir}`);
  }
  let buildMeta = null;
  const buildPath = path.join(hermesDir, 'hermes-build.json');
  if (fs.existsSync(buildPath)) {
    buildMeta = JSON.parse(fs.readFileSync(buildPath, 'utf8'));
  }

  const css = extractCss(assetsDir);
  const js = extractJs(assetsDir);

  return {
    schemaVersion: 1,
    source: 'hermes-agent-webapp',
    extractedAt: new Date().toISOString(),
    hermesDir,
    buildMeta,
    summary: {
      cssFiles: css.cssFileCount,
      jsFiles: js.jsFileCount,
      keyframes: css.keyframes.length,
      hoverReveals: css.hoverRevealCount,
      menuItems: js.menuItems.length,
      checkboxItems: js.checkboxItems.length,
      actionCopyItems: js.actionCopyItems.length,
      ariaControls: js.ariaControls.length,
      shortcuts: js.shortcuts.length,
    },
    css,
    js,
  };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const args = parseArgs(process.argv);
  const manifest = extractHermesUi(args.hermesDir);
  if (args.out) {
    fs.mkdirSync(path.dirname(args.out), { recursive: true });
    fs.writeFileSync(args.out, JSON.stringify(manifest, null, 2));
    console.log(`Wrote Hermes UI manifest to ${args.out}`);
  } else {
    console.log(JSON.stringify(manifest.summary, null, 2));
  }
}
