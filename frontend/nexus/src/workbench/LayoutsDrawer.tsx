import { useEffect, useRef, useState } from 'react';
import { Pencil, Plus, Save, X } from 'lucide-react';
import { ADD_MENU_PANELS, type PanelId } from '../registry/panels.ts';
import {
  BUILTIN_TEMPLATES,
  applyTemplate,
  computeDiagramRects,
  deleteCustomTemplate,
  findCustomByName,
  findPrimaryGroup,
  listGroups,
  openPanelInGroup,
  renameCustomTemplate,
  resetWorkbench,
  saveCustomTemplate,
  setMode,
  splitGroupWithPanel,
  type DiagramRect,
  type WorkbenchState,
  type WorkbenchTemplate,
} from './model.ts';

type Props = {
  state: WorkbenchState;
  onChange: (next: WorkbenchState) => void;
  onClose: () => void;
};

// Hermes-faithful miniature previews for the 5 built-in templates (including nav rail + optional dashed slots).
const BUILTIN_DIAGRAMS: Record<string, DiagramRect[]> = {
  default: [
    { x: 0, y: 0, w: 17, h: 64 },
    { x: 19, y: 0, w: 54, h: 64 },
    { x: 75, y: 0, w: 25, h: 38 },
    { x: 75, y: 40, w: 25, h: 24 },
  ],
  basic: [
    { x: 0, y: 0, w: 17, h: 64 },
    { x: 19, y: 0, w: 57, h: 46 },
    { x: 19, y: 49, w: 57, h: 15, dashed: true },
    { x: 79, y: 0, w: 21, h: 64, dashed: true },
  ],
  focus: [
    { x: 0, y: 0, w: 17, h: 64 },
    { x: 19, y: 0, w: 81, h: 46 },
    { x: 19, y: 49, w: 81, h: 15, dashed: true },
  ],
  'terminal-deck': [
    { x: 0, y: 0, w: 17, h: 46 },
    { x: 19, y: 0, w: 58, h: 46 },
    { x: 79, y: 0, w: 21, h: 46, dashed: true },
    { x: 0, y: 48, w: 100, h: 16 },
  ],
  quad: [
    { x: 0, y: 0, w: 24, h: 46 },
    { x: 26, y: 0, w: 74, h: 46 },
    { x: 0, y: 48, w: 56, h: 16 },
    { x: 58, y: 48, w: 42, h: 16 },
  ],
};

function TemplateDiagram({ template }: { template: WorkbenchTemplate }) {
  const rects = BUILTIN_DIAGRAMS[template.id] ?? computeDiagramRects(template.root);
  return (
    <svg aria-hidden="true" viewBox="0 0 100 64" className="jg-ld-diagram">
      {rects.map((r, i) => (
        <rect
          key={i}
          x={r.x}
          y={r.y}
          width={r.w}
          height={r.h}
          rx="2"
          fill={r.dashed ? 'none' : 'currentColor'}
          stroke={r.dashed ? 'currentColor' : 'none'}
          strokeDasharray="4 3"
        />
      ))}
    </svg>
  );
}

export function LayoutsDrawer({ state, onChange, onClose }: Props) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [building, setBuilding] = useState(false);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState('');
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState('');
  const [splitPanel, setSplitPanel] = useState<PanelId>('files');
  const [splitDir, setSplitDir] = useState<'horizontal' | 'vertical'>('horizontal');

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (!el.open) el.showModal();
    return () => { if (el.open) el.close(); };
  }, []);

  const primaryGroup = findPrimaryGroup(state.root);
  const groups = listGroups(state.root);

  function renderTemplateCard(tpl: WorkbenchTemplate) {
    const active = state.templateId === tpl.id && state.mode === 'advanced';
    const isRenaming = renamingId === tpl.id;
    return (
      <div key={tpl.id} className="jg-ld-template-wrap">
        {isRenaming ? (
          <form
            className="jg-ld-rename-form"
            onSubmit={(e) => {
              e.preventDefault();
              const trimmed = renameDraft.trim();
              if (trimmed) onChange(renameCustomTemplate(state, tpl.id, trimmed));
              setRenamingId(null);
              setRenameDraft('');
            }}
          >
            <input
              type="text"
              className="jg-ld-input"
              aria-label={`Rename ${tpl.name}`}
              value={renameDraft}
              maxLength={40}
              autoFocus
              onChange={(e) => setRenameDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.stopPropagation();
                  setRenamingId(null);
                  setRenameDraft('');
                }
              }}
            />
            <button type="submit" className="jg-ld-btn jg-ld-btn-primary">Save</button>
          </form>
        ) : (
          <button
            type="button"
            className="jg-ld-template-btn"
            aria-pressed={active}
            title={tpl.name}
            onClick={() => onChange(applyTemplate(state, tpl.id))}
          >
            <TemplateDiagram template={tpl} />
            <span>{tpl.name}</span>
          </button>
        )}
        {!tpl.builtin && !isRenaming && (
          <div className="jg-ld-card-actions">
            <button
              type="button"
              className="jg-ld-rename"
              aria-label={`Rename ${tpl.name}`}
              title={`Rename ${tpl.name}`}
              onClick={() => { setRenamingId(tpl.id); setRenameDraft(tpl.name); }}
            >
              <Pencil size={11} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="jg-ld-delete"
              aria-label={`Delete ${tpl.name}`}
              title={`Delete ${tpl.name}`}
              onClick={() => onChange(deleteCustomTemplate(state, tpl.id))}
            >
              <X size={12} aria-hidden="true" />
            </button>
          </div>
        )}
      </div>
    );
  }

  return (
    <dialog
      ref={dialogRef}
      className="jg-layouts-dialog"
      aria-labelledby="jg-layouts-title"
      onCancel={(e) => { e.preventDefault(); onClose(); }}
      onClick={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        if (e.target === dialogRef.current && (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom)) {
          onClose();
        }
      }}
    >
      <header className="jg-ld-head">
        <h2 id="jg-layouts-title">Layouts</h2>
        <button
          type="button"
          className="jg-ld-btn"
          onClick={() => {
            onChange(resetWorkbench(state));
            setBuilding(false);
            setSaving(false);
          }}
        >
          Reset
        </button>
        <button type="button" className="jg-ld-btn jg-ld-btn-primary" onClick={onClose}>
          Done
        </button>
      </header>

      <p className="jg-ld-sub">Pick a layout, or drag panes between zones.</p>
      <kbd className="jg-ld-kbd">⌘⇧\</kbd>

      <h3 className="jg-ld-section-title">Interface mode</h3>
      <div className="jg-ld-modes">
        <button
          type="button"
          className="jg-ld-mode-card"
          aria-pressed={state.mode === 'simple'}
          onClick={() => { setBuilding(false); setSaving(false); onChange(setMode(state, 'simple')); }}
        >
          <b>Simple</b>
          For talking to your agent. Sidebar and chat; no terminal, file or diff panes.
        </button>
        <button
          type="button"
          className="jg-ld-mode-card"
          aria-pressed={state.mode === 'advanced'}
          onClick={() => onChange(setMode(state, 'advanced'))}
        >
          <b>Advanced</b>
          For developers. Terminal, files, diffs, statusbar and layouts, as you set them.
        </button>
      </div>
      <p className="jg-ld-note">Changes what is shown, not what the agent can do.</p>

      <h3 className="jg-ld-section-title">Templates</h3>
      <div className="jg-ld-templates">
        {BUILTIN_TEMPLATES.map(renderTemplateCard)}
      </div>

      <h3 className="jg-ld-section-title">Custom</h3>
      {state.customTemplates.length > 0 && (
        <div className="jg-ld-templates">
          {state.customTemplates.map(renderTemplateCard)}
        </div>
      )}

      <button
        type="button"
        className="jg-ld-new"
        aria-expanded={building}
        onClick={() => {
          const next = !building;
          setBuilding(next);
          if (next && state.mode === 'simple') onChange(setMode(state, 'advanced'));
        }}
      >
        <Plus size={14} aria-hidden="true" /> New grid layout
      </button>

      {building && (
        <div className="jg-ld-builder">
          <div className="jg-ld-builder-row">
            <span>Add panel</span>
            <select aria-label="Panel to add" value={splitPanel} onChange={(e) => setSplitPanel(e.target.value as PanelId)}>
              {ADD_MENU_PANELS.map((p) => (
                <option key={p.id} value={p.id}>{p.label}</option>
              ))}
            </select>
          </div>
          <div className="jg-ld-builder-row">
            <span>Placement</span>
            <select aria-label="Split direction" value={splitDir} onChange={(e) => setSplitDir(e.target.value as 'horizontal' | 'vertical')}>
              <option value="horizontal">Split right (column)</option>
              <option value="vertical">Split down (row)</option>
            </select>
          </div>
          <div className="jg-ld-builder-row">
            <button
              type="button"
              className="jg-ld-btn jg-ld-btn-primary"
              onClick={() => {
                const target = groups.find((g) => g.id !== primaryGroup?.id) ?? primaryGroup;
                if (target) onChange(splitGroupWithPanel(state, target.id, splitPanel, splitDir));
              }}
            >
              Add split group
            </button>
            <button
              type="button"
              className="jg-ld-btn"
              onClick={() => {
                const target = groups.find((g) => g.id !== primaryGroup?.id) ?? primaryGroup;
                if (target) onChange(openPanelInGroup(state, target.id, splitPanel));
              }}
            >
              Add as tab
            </button>
          </div>
        </div>
      )}

      {saving ? (
        <form
          className="jg-ld-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim()) return;
            onChange(saveCustomTemplate(state, name));
            setName('');
            setSaving(false);
            setBuilding(false);
          }}
        >
          <input
            aria-label="Template name"
            autoFocus
            value={name}
            placeholder="Template name"
            maxLength={40}
            onChange={(e) => setName(e.target.value)}
          />
          <button type="submit" className="jg-ld-btn jg-ld-btn-primary" disabled={!name.trim()}>
            {findCustomByName(state, name) ? 'Replace' : 'Save'}
          </button>
        </form>
      ) : (
        <button
          type="button"
          className="jg-ld-save-trigger"
          onClick={() => {
            if (state.mode === 'simple') onChange(setMode(state, 'advanced'));
            setSaving(true);
          }}
        >
          <Save size={14} aria-hidden="true" /> Save current arrangement as a template
        </button>
      )}
    </dialog>
  );
}
