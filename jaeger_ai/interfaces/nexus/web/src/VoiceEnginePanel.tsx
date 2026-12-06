import { useCallback, useEffect, useState } from 'react';

type VoicePreset = { id: string; label: string; gender?: string };
type VoiceEngineItem = {
  id: string;
  label: string;
  summary: string;
  available: boolean;
  cached: boolean;
  active: boolean;
  recommended?: boolean;
  supports_instruct?: boolean;
  default_voice: string;
  voices: VoicePreset[];
};

type EnginesPayload = {
  ok?: boolean;
  ready?: boolean;
  why?: string;
  engine?: string;
  voice?: string;
  instruct?: string;
  engines?: VoiceEngineItem[];
};

export function VoiceEnginePanel({ compact = false }: { compact?: boolean }) {
  const [data, setData] = useState<EnginesPayload | null>(null);
  const [engine, setEngine] = useState<string>('chatterbox_turbo');
  const [voice, setVoice] = useState<string>('default');
  const [instruct, setInstruct] = useState<string>('Warm, calm, natural conversational companion tone');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  const load = useCallback(async () => {
    try {
      const res = await fetch('agent/voice/engines', { cache: 'no-store' });
      if (!res.ok) return;
      const json: EnginesPayload = await res.json();
      setData(json);
      if (json.engine) setEngine(json.engine);
      if (json.voice) setVoice(json.voice);
      if (typeof json.instruct === 'string' && json.instruct) setInstruct(json.instruct);
    } catch {
      // ignore transient poll failures
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const engines = data?.engines || [];
  const selectedSpec = engines.find(e => e.id === engine) || engines[0];

  const onEngineChange = (nextId: string) => {
    setEngine(nextId);
    const spec = engines.find(e => e.id === nextId);
    if (spec) {
      setVoice(spec.default_voice);
    }
  };

  const applyEngine = async (testPhrase = '') => {
    setBusy(true);
    setMsg(testPhrase ? 'Switching & speaking sample…' : 'Switching voice engine…');
    try {
      const res = await fetch('agent/voice/engine', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger': '1' },
        body: JSON.stringify({
          engine,
          voice,
          instruct: selectedSpec?.supports_instruct ? instruct : undefined,
          test_phrase: testPhrase,
        }),
      });
      const json = await res.json().catch(() => ({}));
      if (!res.ok || json.ok === false) {
        setMsg(String(json.error || 'Failed to switch voice engine'));
      } else {
        setMsg(
          `Active: ${json.voice?.label || engine} (${json.voice?.voice || voice})` +
          (json.ms ? ` · switched in ${json.ms} ms` : '')
        );
        // Play browser PCM fallback if host duplex isn't running and test returned PCM
        if (testPhrase && json.sample?.pcm && json.sample?.rate) {
          try {
            const raw = Uint8Array.from(atob(json.sample.pcm), c => c.charCodeAt(0));
            const i16 = new Int16Array(raw.buffer);
            const f32 = new Float32Array(i16.length);
            for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;
            const ctx = new AudioContext();
            const buf = ctx.createBuffer(1, f32.length, Number(json.sample.rate) || 24000);
            buf.getChannelData(0).set(f32);
            const src = ctx.createBufferSource();
            src.buffer = buf;
            src.connect(ctx.destination);
            src.start();
          } catch {
            // speaker playback may already be handled by host duplex
          }
        }
        await load();
      }
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      style={
        compact
          ? {
              padding: 16,
              borderRadius: 14,
              border: '1px solid var(--line, rgba(255,255,255,0.1))',
              background: 'var(--panel, rgba(255,255,255,0.03))',
              display: 'grid',
              gap: 10,
            }
          : undefined
      }
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
        <h3 style={compact ? { margin: 0, fontSize: 15 } : undefined}>Voice &amp; Speech Engine</h3>
        <span style={{ fontSize: 12, opacity: 0.78 }}>
          {data?.ready ? `Active: ${data.engine || engine}` : (data?.why || 'Loading…')}
        </span>
      </div>

      {!engines.length ? (
        <p className="dim" style={{ margin: 0, fontSize: 12.5 }}>
          {data?.why || 'Connecting to local neural voice worker…'}
        </p>
      ) : (
        <div style={{ display: 'grid', gap: 10 }}>
          <label style={{ display: 'grid', gap: 4, fontSize: 13 }}>
            <span>Local TTS Engine (1 resident at a time · Apple Silicon 32 GB safe)</span>
            <select
              aria-label="Local TTS engine"
              value={engine}
              disabled={busy}
              onChange={e => onEngineChange(e.target.value)}
              style={{ padding: '7px 10px', borderRadius: 8 }}
            >
              {engines.map(item => (
                <option key={item.id} value={item.id} disabled={!item.available}>
                  {item.label}
                  {item.recommended ? ' ★ Recommended' : ''}
                  {item.cached ? ' · Cached' : ' · Downloads on first use'}
                </option>
              ))}
            </select>
          </label>

          {selectedSpec ? (
            <div style={{ fontSize: 12, opacity: 0.75 }}>{selectedSpec.summary}</div>
          ) : null}

          {selectedSpec && selectedSpec.voices.length > 0 ? (
            <label style={{ display: 'grid', gap: 4, fontSize: 13 }}>
              <span>Voice Preset</span>
              <select
                aria-label="Voice preset"
                value={voice}
                disabled={busy}
                onChange={e => setVoice(e.target.value)}
                style={{ padding: '7px 10px', borderRadius: 8 }}
              >
                {selectedSpec.voices.map(v => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </select>
            </label>
          ) : null}

          {selectedSpec?.supports_instruct ? (
            <label style={{ display: 'grid', gap: 4, fontSize: 13 }}>
              <span>Delivery / Tone Instruction (Qwen3-TTS)</span>
              <input
                type="text"
                value={instruct}
                disabled={busy}
                onChange={e => setInstruct(e.target.value)}
                placeholder="Warm, calm, natural conversational companion tone"
                style={{ padding: '7px 10px', borderRadius: 8 }}
              />
            </label>
          ) : null}

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <button type="button" className="primary" disabled={busy} onClick={() => void applyEngine('')}>
              {busy ? 'Switching…' : 'Apply Engine'}
            </button>
            <button
              type="button"
              className="ghost"
              disabled={busy}
              onClick={() => void applyEngine("Hey... okay, I'm here. Give me a second to focus... there you are. How are you doing?")}
            >
              Test Voice
            </button>
            {msg ? <small className="dim">{msg}</small> : null}
          </div>
        </div>
      )}
    </section>
  );
}
