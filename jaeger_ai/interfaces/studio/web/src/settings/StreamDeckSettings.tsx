import { useCallback, useEffect, useRef, useState } from 'react';
import { SettingsPage } from '../SettingsPage';

type KeyActionSpec = {
  id: string;
  label: string;
  group: string;
  hint: string;
};

type WallpaperItem = {
  name: string;
  path: string;
  size_bytes: number;
  url: string;
  active: boolean;
  in_gallery: boolean;
  legacy?: boolean;
};

type DeckSettingsPayload = {
  awake_brightness: number;
  idle_brightness: number;
  quiet_brightness: number;
  wallpaper_path: string;
  wallpaper_mode: string;
  standby_mode: 'photo' | 'slideshow' | 'black';
  slideshow_interval_s: number;
  wallpaper_gallery: string[];
  key_layout: string[];
  wallpaper_loaded?: boolean;
};

type DeckStateResponse = {
  ok?: boolean;
  droid_awake?: boolean;
  estop_latched?: boolean;
  quiet_hours?: boolean;
  quiet_window?: { start_hour: number; end_hour: number };
  deck_wallpaper_mode?: string;
  deck_wallpaper_visible?: boolean;
  autonomy?: { score: number; level: number; label: string; mind_mode?: string };
  approvals?: { pending_count: number };
  audio_output?: { short_label?: string; default_name?: string; is_internal?: boolean };
  inputs?: {
    mic?: { live?: boolean };
    eyes?: { live?: boolean; tracking?: boolean; mode?: string };
    live_vision?: { live?: boolean };
    screen?: { live?: boolean };
    watch_audio?: { live?: boolean };
  };
  native_deck?: {
    owner?: string;
    brightness?: number | null;
    hid?: { connected?: boolean; last_error?: string };
    available_actions?: KeyActionSpec[];
    default_key_layout?: string[];
    settings?: DeckSettingsPayload;
  };
};

const BRIGHTNESS_CONTROLS = [
  { key: 'awake_brightness', label: 'Awake Cockpit Brightness', min: 10, max: 100, fallback: 90 },
  { key: 'idle_brightness', label: 'Daytime Standby Brightness', min: 5, max: 100, fallback: 55 },
  { key: 'quiet_brightness', label: 'Night / Quiet-Hours Brightness', min: 0, max: 50, fallback: 8 },
] as const;
type BrightnessField = (typeof BRIGHTNESS_CONTROLS)[number]['key'];
const rangeKeys = new Set(['ArrowLeft', 'ArrowRight', 'ArrowDown', 'ArrowUp', 'Home', 'End', 'PageUp', 'PageDown']);

const INTERVAL_OPTIONS = [
  { value: 30, label: '30 seconds' },
  { value: 120, label: '2 minutes' },
  { value: 300, label: '5 minutes' },
  { value: 900, label: '15 minutes' },
  { value: 1800, label: '30 minutes' },
  { value: 3600, label: '1 hour' },
];

const POST_HEADERS = {
  'Content-Type': 'application/json',
  'X-Jaeger-Request': '1',
};

function shortKeyLabel(actionId: string, catalog: KeyActionSpec[]): { top: string; main: string; color: string } {
  const map: Record<string, { top: string; main: string; color: string }> = {
    'mode.cycle': { top: 'STATE', main: 'MODE', color: '#a5b4fc' },
    'autonomy.cycle': { top: 'AUTO', main: 'SCORE', color: '#d8b4fe' },
    'approvals.approve_next': { top: 'GATE', main: 'APPROVE', color: '#fcd34d' },
    'system.status': { top: 'VITALS', main: 'RAM/GPU', color: '#6ee7b7' },
    'estop.toggle': { top: 'SAFETY', main: 'E-STOP', color: '#fca5a5' },
    'duplex.toggle': { top: 'SENSE', main: 'MIC', color: '#67e8f9' },
    'droid.eyes_cycle': { top: 'SENSE', main: 'EYES', color: '#6ee7b7' },
    'droid.wake_ritual': { top: 'CORE', main: 'WAKE', color: '#7dd3fc' },
    'droid.live_vision_toggle': { top: 'SENSE', main: 'VISION', color: '#d8b4fe' },
    'screen.toggle': { top: 'SENSE', main: 'SCREEN', color: '#7dd3fc' },
    'watch.toggle': { top: 'SENSE', main: 'WATCH', color: '#f9a8d4' },
    'droid.headlights_toggle': { top: 'DESK', main: 'LIGHTS', color: '#fde68a' },
    'audio.output_toggle': { top: 'MEDIA', main: 'AUDIO', color: '#67e8f9' },
    'droid.look_now': { top: 'GLANCE', main: 'LOOK', color: '#7dd3fc' },
    'droid.sleep_mode': { top: 'STANDBY', main: 'SLEEP', color: '#fcd34d' },
    'voice.interrupt': { top: 'CUT', main: 'STOP', color: '#fdba74' },
    'droid.camera_toggle': { top: 'LINK 2', main: 'CAM', color: '#86efac' },
    'droid.track_toggle': { top: 'GIMBAL', main: 'TRACK', color: '#5eead4' },
    'daily.brief': { top: 'ASSIST', main: 'BRIEF', color: '#a5b4fc' },
    'webui.toggle': { top: 'UI', main: 'WEB UI', color: '#93c5fd' },
    none: { top: '', main: 'BLANK', color: '#cbd5e1' },
  };
  if (map[actionId]) return map[actionId];
  const found = catalog.find(a => a.id === actionId);
  return { top: 'KEY', main: (found?.label || actionId).slice(0, 8).toUpperCase(), color: '#94a3b8' };
}

export function StreamDeckSettings() {
  const [deck, setDeck] = useState<DeckStateResponse | null>(null);
  const [wallpapers, setWallpapers] = useState<WallpaperItem[]>([]);
  const [selectedKey, setSelectedKey] = useState<number | null>(null);
  const [previewMode, setPreviewMode] = useState<'awake' | 'standby'>('awake');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const writing = useRef(false);
  const refreshSequence = useRef(0);

  const [brightnessDraft, setBrightnessDraft] = useState<Partial<Record<BrightnessField, number>>>({});
  const [quietStartDraft, setQuietStartDraft] = useState<number | null>(null);
  const [quietEndDraft, setQuietEndDraft] = useState<number | null>(null);
  const quietStart = quietStartDraft ?? deck?.quiet_window?.start_hour ?? 22;
  const quietEnd = quietEndDraft ?? deck?.quiet_window?.end_hour ?? 6;

  const refresh = useCallback(async () => {
    const sequence = ++refreshSequence.current;
    try {
      const [sRes, wRes] = await Promise.all([
        fetch('/api/deck/state', { cache: 'no-store' }),
        fetch('/api/deck/wallpapers', { cache: 'no-store' }),
      ]);
      if (sRes.ok) {
        const data: DeckStateResponse = await sRes.json();
        if (sequence === refreshSequence.current) setDeck(data);
      }
      if (wRes.ok) {
        const wj = await wRes.json();
        if (sequence === refreshSequence.current) setWallpapers(Array.isArray(wj.wallpapers) ? wj.wallpapers : []);
      }
    } catch {
      if (sequence === refreshSequence.current) setNotice('Droid bridge offline — open Jaeger AI.app to manage Stream Deck.');
    }
  }, []);

  useEffect(() => {
    void refresh();
    const id = window.setInterval(() => {
      if (!writing.current) void refresh();
    }, 4000);
    return () => {
      window.clearInterval(id);
      refreshSequence.current++;
    };
  }, [refresh]);

  const beginWrite = () => {
    if (writing.current) return false;
    writing.current = true;
    refreshSequence.current++;
    setBusy(true);
    setNotice('');
    return true;
  };

  const finishWrite = () => {
    writing.current = false;
    setBusy(false);
  };

  const saveSettings = async (patch: Record<string, unknown>, message?: string) => {
    if (!beginWrite()) return false;
    try {
      const res = await fetch('/api/deck/settings', {
        method: 'POST',
        headers: POST_HEADERS,
        body: JSON.stringify(patch),
      });
      const data = await res.json().catch(() => ({ ok: false }));
      if (!res.ok || data.ok !== true) {
        setNotice(String(data.error || 'Could not update Stream Deck settings'));
        return false;
      }
      await refresh();
      if (message) setNotice(message);
      return true;
    } catch {
      setNotice('Could not update Stream Deck settings. Try again.');
      return false;
    } finally {
      finishWrite();
    }
  };

  const handleFileUpload = async (files: FileList | null) => {
    if (!files || files.length === 0 || !beginWrite()) return;
    try {
      let saved = 0;
      let failure = '';
      for (const file of Array.from(files)) {
        const dataUrl = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ''));
          reader.onerror = () => reject(new Error('Could not read file'));
          reader.readAsDataURL(file);
        });
        const res = await fetch('/api/deck/wallpapers', {
          method: 'POST',
          headers: POST_HEADERS,
          body: JSON.stringify({
            filename: file.name,
            data_base64: dataUrl,
            set_active: true,
          }),
        });
        const data = await res.json().catch(() => ({ ok: false }));
        if (!res.ok || data.ok !== true) {
          failure = String(data.error || `Upload failed for ${file.name}`);
          break;
        }
        saved++;
      }
      if (saved) await refresh();
      setNotice(failure || (saved === 1 ? 'Photo saved locally.' : `${saved} photos saved locally.`));
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      finishWrite();
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const deletePhoto = async (name: string) => {
    if (!beginWrite()) return;
    try {
      const res = await fetch('/api/deck/wallpapers/delete', {
        method: 'POST',
        headers: POST_HEADERS,
        body: JSON.stringify({ name }),
      });
      const data = await res.json().catch(() => ({ ok: false }));
      if (!res.ok || data.ok !== true) {
        setNotice(String(data.error || 'Delete failed'));
      } else {
        setNotice(`Removed ${name}`);
      }
      await refresh();
    } catch {
      setNotice(`Could not remove ${name}. Try again.`);
    } finally {
      finishWrite();
    }
  };

  const toggleInSlideshow = async (wp: WallpaperItem) => {
    const curGallery = deck?.native_deck?.settings?.wallpaper_gallery || [];
    const next = curGallery.includes(wp.path)
      ? curGallery.filter(p => p !== wp.path)
      : [...curGallery, wp.path];
    await saveSettings({ wallpaper_gallery: next }, 'Updated slideshow photos.');
  };

  const setKeyAction = async (keyIndex: number, actionId: string) => {
    const cur = [...(deck?.native_deck?.settings?.key_layout || deck?.native_deck?.default_key_layout || [])];
    if (cur.length !== 15) return;
    cur[keyIndex] = actionId;
    if (await saveSettings({ key_layout: cur }, `Updated key ${keyIndex + 1} → ${actionId}`)) setSelectedKey(null);
  };

  const nd = deck?.native_deck;
  const cfg = nd?.settings;
  const hidConnected = Boolean(nd?.hid?.connected);
  const catalog = nd?.available_actions || [];
  const keyLayout = cfg?.key_layout || nd?.default_key_layout || [];
  const standbyMode = cfg?.standby_mode || 'photo';
  const wallpaperMode = deck?.deck_wallpaper_mode || cfg?.wallpaper_mode || 'auto';
  const activeWallpaper = wallpapers.find(w => w.active) || wallpapers[0] || null;
  const showStandbyWallpaper = standbyMode !== 'black' &&
    (deck?.deck_wallpaper_visible ?? (wallpaperMode === 'on' || (wallpaperMode === 'auto' && !deck?.quiet_hours)));

  const commitBrightness = async (key: BrightnessField, value: number) => {
    const saved = cfg?.[key] ?? BRIGHTNESS_CONTROLS.find(control => control.key === key)?.fallback;
    if (value === saved || await saveSettings({ [key]: value })) {
      setBrightnessDraft(current => ({ ...current, [key]: undefined }));
    }
  };

  const groupedCatalog = catalog.reduce<Record<string, KeyActionSpec[]>>((acc, item) => {
    (acc[item.group] ||= []).push(item);
    return acc;
  }, {});

  return (
    <SettingsPage
      title="Stream Deck"
      hint="Physical 15-key Droid cockpit, standby photo slideshow, brightness schedule, and per-key customization. Uploaded photos stay strictly local in ~/.jaeger/deck-wallpapers/."
    >
      {notice ? (
        <div
          role="status"
          style={{
            padding: '10px 14px',
            borderRadius: 10,
            background: 'rgba(56,189,248,0.12)',
            border: '1px solid rgba(56,189,248,0.32)',
            fontSize: 13,
            marginBottom: 12,
          }}
        >
          {notice}
        </div>
      ) : null}

      <section className="settings-section">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <div>
            <h2 style={{ margin: 0 }}>Hardware Status</h2>
            <p style={{ margin: '4px 0 0' }}>
              {hidConnected
                ? `Connected directly via Jaeger native USB HID · Brightness ${nd?.brightness ?? '—'}% · ${deck?.droid_awake ? 'Awake Cockpit' : 'Standby'}`
                : nd?.hid?.last_error || 'Stream Deck V2 not detected on USB.'}
            </p>
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
            <span
              style={{
                fontSize: 12,
                padding: '4px 10px',
                borderRadius: 999,
                background: hidConnected ? 'rgba(16,185,129,0.18)' : 'rgba(239,68,68,0.16)',
                color: hidConnected ? '#34d399' : '#f87171',
                fontWeight: 600,
              }}
            >
              {hidConnected ? 'USB HID Owned' : 'Disconnected'}
            </span>
            <a href="#droid" style={{ fontSize: 13 }}>Open Droid Console →</a>
          </div>
        </div>
      </section>

      <section className="settings-section">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 12 }}>
          <div>
            <h2 style={{ margin: 0 }}>Live 5×3 Key Map</h2>
            <p style={{ margin: '4px 0 0' }}>
              Select a key in Awake mode to reassign it. Standby shows the configured Wake keys and any latched E-Stop.
            </p>
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            <button
              type="button"
              disabled={busy}
              aria-pressed={previewMode === 'awake'}
              onClick={() => setPreviewMode('awake')}
              style={{ opacity: previewMode === 'awake' ? 1 : 0.6 }}
            >
              Awake Cockpit
            </button>
            <button
              type="button"
              disabled={busy}
              aria-pressed={previewMode === 'standby'}
              onClick={() => { setPreviewMode('standby'); setSelectedKey(null); }}
              style={{ opacity: previewMode === 'standby' ? 1 : 0.6 }}
            >
              Standby Preview
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void saveSettings({ reset_key_layout: true }, 'Reset all 15 keys to the default Droid Cockpit.')}
            >
              Reset Default
            </button>
          </div>
        </div>

        <div
          style={{
            position: 'relative',
            display: 'grid',
            gridTemplateColumns: 'repeat(5, minmax(0, 1fr))',
            gap: 10,
            padding: 16,
            borderRadius: 16,
            background: '#090d14',
            border: '1px solid rgba(255,255,255,0.12)',
            maxWidth: 640,
            overflow: 'hidden',
          }}
        >
          {previewMode === 'standby' && showStandbyWallpaper && activeWallpaper ? (
            <img
              src={`/api${activeWallpaper.url}`}
              alt="Standby wallpaper preview"
              style={{
                position: 'absolute',
                inset: 16,
                width: 'calc(100% - 32px)',
                height: 'calc(100% - 32px)',
                objectFit: 'cover',
                borderRadius: 10,
                opacity: 0.48,
                pointerEvents: 'none',
              }}
            />
          ) : null}

          {Array.from({ length: 15 }, (_, idx) => {
            const actId = keyLayout[idx] || 'none';
            const meta = shortKeyLabel(actId, catalog);
            const isWake = actId === 'droid.wake_ritual';
            const latchedStop = previewMode === 'standby' && actId === 'estop.toggle' && deck?.estop_latched;
            const isSelected = selectedKey === idx;
            const standbyBlank = previewMode === 'standby' && !isWake && !latchedStop;
            const actionLabel = catalog.find(action => action.id === actId)?.label || [meta.top, meta.main].filter(Boolean).join(' ');
            const keyLabel = standbyBlank ? 'Inactive in standby' : latchedStop ? 'Emergency stop latched' : actionLabel;
            return (
              <button
                key={idx}
                type="button"
                disabled={busy || previewMode === 'standby' || keyLayout.length !== 15}
                aria-label={`Key ${idx + 1}: ${keyLabel}`}
                aria-pressed={isSelected}
                onClick={() => setSelectedKey(isSelected ? null : idx)}
                style={{
                  position: 'relative',
                  aspectRatio: '1 / 1',
                  borderRadius: 12,
                  border: isSelected
                    ? '2px solid #38bdf8'
                    : `1.5px solid ${standbyBlank ? 'rgba(255,255,255,0.16)' : meta.color}`,
                  background: standbyBlank
                    ? (showStandbyWallpaper && activeWallpaper ? 'rgba(6,10,16,0.34)' : '#04060a')
                    : 'rgba(13,20,32,0.92)',
                  color: '#f8fafc',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 3,
                    cursor: previewMode === 'awake' && !busy ? 'pointer' : 'default',
                  padding: 6,
                }}
                title={`Key ${idx + 1}: ${actId}`}
              >
                <span style={{ position: 'absolute', top: 4, left: 6, fontSize: 9, color: '#cbd5e1' }}>{idx + 1}</span>
                {standbyBlank ? (
                  <span style={{ fontSize: 10, color: '#cbd5e1' }}>
                    {showStandbyWallpaper && activeWallpaper ? 'PHOTO' : 'OFF'}
                  </span>
                ) : (
                  <>
                    <span style={{ fontSize: 9, fontWeight: 700, letterSpacing: '0.06em', color: meta.color }}>
                      {meta.top}
                    </span>
                    <span style={{ fontSize: 12, fontWeight: 700 }}>
                      {isWake && previewMode === 'standby' ? 'WAKE' : latchedStop ? 'LATCHED' : meta.main}
                    </span>
                  </>
                )}
              </button>
            );
          })}
        </div>

        {selectedKey !== null ? (
          <div
            style={{
              marginTop: 14,
              padding: 14,
              borderRadius: 12,
              border: '1px solid rgba(56,189,248,0.35)',
              background: 'rgba(15,23,42,0.55)',
              display: 'grid',
              gap: 12,
              maxWidth: 640,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong>Assign Key #{selectedKey + 1}</strong>
              <button type="button" onClick={() => setSelectedKey(null)}>Close</button>
            </div>
            {Object.entries(groupedCatalog).map(([group, items]) => (
              <div key={group} style={{ display: 'grid', gap: 6 }}>
                <div style={{ fontSize: 11, textTransform: 'uppercase', letterSpacing: '0.08em', opacity: 0.65 }}>{group}</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {items.map(item => {
                    const active = keyLayout[selectedKey] === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        disabled={busy}
                        aria-pressed={active}
                        onClick={() => void setKeyAction(selectedKey, item.id)}
                        title={item.hint}
                        style={{
                          fontSize: 12,
                          padding: '6px 10px',
                          borderRadius: 8,
                          border: active ? '1.5px solid #38bdf8' : '1px solid rgba(255,255,255,0.14)',
                          background: active ? 'rgba(56,189,248,0.18)' : 'rgba(255,255,255,0.04)',
                        }}
                      >
                        {item.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        ) : null}
      </section>

      <section className="settings-section">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <div>
            <h2 style={{ margin: 0 }}>Standby Wallpaper &amp; Slideshow</h2>
            <p style={{ margin: '4px 0 0' }}>
              Upload personal photos (kept strictly local on this Mac) or choose Stealth Black around the WAKE button.
            </p>
          </div>
          <div>
            <input
              ref={fileInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              multiple
              style={{ display: 'none' }}
              onChange={e => void handleFileUpload(e.target.files)}
            />
            <button type="button" disabled={busy} onClick={() => fileInputRef.current?.click()}>
              + Upload Photo(s)
            </button>
          </div>
        </div>

        <div style={{ display: 'grid', gap: 12, marginTop: 14 }}>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: 13, opacity: 0.75, minWidth: 120 }}>Standby style</span>
            {(['photo', 'slideshow', 'black'] as const).map(mode => (
              <button
                key={mode}
                type="button"
                disabled={busy}
                aria-pressed={standbyMode === mode}
                onClick={() => void saveSettings({ standby_mode: mode }, `Standby style set to ${mode}.`)}
                style={{
                  border: standbyMode === mode ? '1.5px solid #38bdf8' : undefined,
                  background: standbyMode === mode ? 'rgba(56,189,248,0.16)' : undefined,
                }}
              >
                {mode === 'photo' ? 'Single Photo' : mode === 'slideshow' ? 'Photo Slideshow' : 'Stealth Black'}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: 13, opacity: 0.75, minWidth: 120 }}>Daytime rule</span>
            {(['auto', 'on', 'off'] as const).map(wm => (
              <button
                key={wm}
                type="button"
                disabled={busy}
                aria-pressed={wallpaperMode === wm}
                onClick={() => void saveSettings({ wallpaper_mode: wm }, `Wallpaper schedule set to ${wm}.`)}
                style={{
                  border: wallpaperMode === wm ? '1.5px solid #38bdf8' : undefined,
                  background: wallpaperMode === wm ? 'rgba(56,189,248,0.16)' : undefined,
                }}
              >
                {wm === 'auto' ? 'Auto (Off at Night)' : wm === 'on' ? 'Always Show' : 'Always Dark'}
              </button>
            ))}
          </div>

          {standbyMode === 'slideshow' ? (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <span style={{ fontSize: 13, opacity: 0.75, minWidth: 120 }}>Rotate every</span>
              <select
                aria-label="Slideshow interval"
                value={cfg?.slideshow_interval_s || 300}
                disabled={busy}
                onChange={e => void saveSettings({ slideshow_interval_s: Number(e.target.value) }, 'Updated slideshow interval.')}
              >
                {INTERVAL_OPTIONS.map(opt => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </div>
          ) : null}

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 170px), 1fr))',
              gap: 12,
              marginTop: 6,
            }}
          >
            {wallpapers.map(wp => (
              <div
                key={wp.path}
                style={{
                  borderRadius: 12,
                  overflow: 'hidden',
                  border: wp.active ? '2px solid #38bdf8' : '1px solid rgba(255,255,255,0.12)',
                  background: 'rgba(255,255,255,0.03)',
                  display: 'grid',
                }}
              >
                <div style={{ aspectRatio: '5 / 3', background: '#090d14', overflow: 'hidden' }}>
                  <img
                    src={`/api${wp.url}`}
                    alt={wp.name}
                    style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                  />
                </div>
                <div style={{ padding: 10, display: 'grid', gap: 6 }}>
                  <div style={{ fontSize: 12, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={wp.name}>
                    {wp.name}
                  </div>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11.5, opacity: 0.85, cursor: 'pointer' }}>
                    <input
                      type="checkbox"
                      aria-label={`Include ${wp.name} in slideshow`}
                      checked={wp.in_gallery}
                      disabled={busy}
                      onChange={() => void toggleInSlideshow(wp)}
                    />
                    Include in slideshow
                  </label>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    <button
                      type="button"
                      aria-label={wp.active ? `Active wallpaper: ${wp.name}` : `Use ${wp.name} now`}
                      disabled={busy || wp.active}
                      onClick={() => void saveSettings({ wallpaper_path: wp.path, standby_mode: standbyMode === 'black' ? 'photo' : standbyMode }, `Active wallpaper set to ${wp.name}`)}
                      style={{ flex: 1, fontSize: 11.5 }}
                    >
                      {wp.active ? 'Active' : 'Use Now'}
                    </button>
                    {!wp.legacy ? (
                      <button type="button" aria-label={`Remove ${wp.name}`} disabled={busy} onClick={() => void deletePhoto(wp.name)} style={{ fontSize: 11.5 }}>
                        Remove
                      </button>
                    ) : null}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="settings-section">
        <h2>Hardware Brightness &amp; Quiet Hours</h2>
        <div style={{ display: 'grid', gap: 12, maxWidth: 540 }}>
          {BRIGHTNESS_CONTROLS.map(({ key, label, min, max, fallback }) => {
            const value = brightnessDraft[key] ?? cfg?.[key] ?? fallback;
            return (
              <label key={key} style={{ display: 'grid', gap: 4 }}>
                <span style={{ fontSize: 13 }}>{label}: <strong>{value}%</strong></span>
                <input
                  aria-label={label}
                  type="range"
                  min={min}
                  max={max}
                  value={value}
                  disabled={busy || !cfg}
                  onChange={e => setBrightnessDraft(current => ({ ...current, [key]: Number(e.target.value) }))}
                  onPointerUp={e => void commitBrightness(key, e.currentTarget.valueAsNumber)}
                  onKeyUp={e => {
                    if (rangeKeys.has(e.key)) void commitBrightness(key, e.currentTarget.valueAsNumber);
                  }}
                />
              </label>
            );
          })}
          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'center' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
              Quiet starts
              <select aria-label="Quiet starts" disabled={busy} value={quietStart} onChange={e => setQuietStartDraft(Number(e.target.value))}>
                {Array.from({ length: 24 }, (_, h) => (
                  <option key={h} value={h}>{String(h).padStart(2, '0')}:00</option>
                ))}
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
              ends
              <select aria-label="Quiet ends" disabled={busy} value={quietEnd} onChange={e => setQuietEndDraft(Number(e.target.value))}>
                {Array.from({ length: 24 }, (_, h) => (
                  <option key={h} value={h}>{String(h).padStart(2, '0')}:00</option>
                ))}
              </select>
            </label>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                const message = `Quiet hours saved (${String(quietStart).padStart(2, '0')}:00–${String(quietEnd).padStart(2, '0')}:00).`;
                if (await saveSettings({ quiet_start_hour: quietStart, quiet_end_hour: quietEnd }, message)) {
                  setQuietStartDraft(null);
                  setQuietEndDraft(null);
                }
              }}
            >
              Save Quiet Hours
            </button>
          </div>
        </div>
      </section>
    </SettingsPage>
  );
}
