// Her voice: each spoken sentence (an `audio` event: 16-bit PCM, base64, at `rate`) queued and played in order.
export function voice() {
  let ctx: AudioContext | null = null, at = 0;
  const live = new Set<AudioBufferSourceNode>();
  return {
    play(pcm: string, rate: number) {
      ctx ??= new AudioContext();
      if (ctx.state === 'suspended') void ctx.resume();   // WebKit starts it paused; no click is needed to resume
      const bytes = Uint8Array.from(atob(pcm), c => c.charCodeAt(0));
      const n = bytes.length >> 1, view = new DataView(bytes.buffer), buf = ctx.createBuffer(1, n, rate), ch = buf.getChannelData(0);
      for (let i = 0; i < n; i++) ch[i] = view.getInt16(i * 2, true) / 32768;
      const src = ctx.createBufferSource();
      src.buffer = buf; src.connect(ctx.destination);
      at = Math.max(at, ctx.currentTime + 0.05); src.start(at); at += buf.duration;
      live.add(src); src.onended = () => live.delete(src);
    },
    stop() {
      live.forEach(s => { try { s.stop(); } catch { /* already ended */ } });
      live.clear(); at = 0;
    },
  };
}
