export type Preview = {src: string; width: number; height: number} | {error: string};

type Job = {source: string; dark: boolean; done: (value: Preview) => void};
const pending = new Set<Job>();
let running: Job | undefined;
let renderer: Worker | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;

// One bounded worker shared by visible diagrams. It owns no session or durable data.
function dispose() {
  renderer?.terminate();
  renderer = undefined;
  clearTimeout(timer);
}

function next() {
  if (running) return;
  clearTimeout(timer);
  const job = pending.values().next().value;
  if (!job) {
    timer = setTimeout(dispose, 15000);
    return;
  }
  pending.delete(job);
  running = job;
  const finish = (result: Preview) => {
    if (running !== job) return;
    running = undefined;
    job.done(result);
    next();
  };
  const fail = () => {
    if (running !== job) return;
    dispose();
    finish({error:'Preview unavailable. You can still download the Mermaid source.'});
  };
  try {
    renderer ??= new Worker(new URL('./diagram.worker.ts', import.meta.url), {type:'module'});
    renderer.onmessage = event => finish(event.data);
    renderer.onerror = fail;
    timer = setTimeout(fail, 8000);
    renderer.postMessage({source:job.source, dark:job.dark});
  } catch { fail(); }
}

export function requestPreview(source: string, dark: boolean, done: Job['done']) {
  const job = {source, dark, done};
  pending.add(job);
  next();
  return () => {
    pending.delete(job);
    if (job === running) {
      dispose();
      running = undefined;
      next();
    }
  };
}

export function download(blob: Blob, name: string) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

export async function savePng(src: string, name: string) {
  const image = new Image();
  image.src = src;
  await image.decode();
  const canvas = document.createElement('canvas');
  const scale = Math.min(2, 4096 / Math.max(image.naturalWidth, image.naturalHeight));
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const context = canvas.getContext('2d');
  if (!context) throw Error('Canvas unavailable');
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const png = await new Promise<Blob|null>(resolve => canvas.toBlob(resolve, 'image/png'));
  if (!png) throw Error('PNG export failed');
  download(png, name + '.png');
}
