import { renderMermaid } from 'beautiful-mermaid';

// Render in a time-limited worker. The result is only used as an image, never live markup.
export async function diagramImage(source: string, dark: boolean) {
  if (source.length > 16000 || source.split('\n').length > 220 ||
      (source.match(/-->|---|==>|-\.->/g)?.length ?? 0) > 180) {
    throw Error('Diagram exceeds the preview limit. Download the source to view it.');
  }
  const text = source.replace(/^\s*%%[^\n]*$/gm, '').trim();
  if (!/^(?:(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)|sequenceDiagram|stateDiagram(?:-v2)?|classDiagram|erDiagram)\b/i.test(text)
      || !/[;\n]\s*\S/.test(text) || /%%\{|(?:^|[;\n])\s*(?:click|style|classDef|linkStyle|callback|link)\s|<\/?[a-z][^>]*>|@import|url\s*\(/i.test(source)) {
    throw Error('Unsupported diagram syntax. You can still view or download the source.');
  }
  const svg = (await renderMermaid(text, {
    font: 'system-ui', padding: 22,
    ...(dark ? { bg: '#161a22', fg: '#edf1f7', surface: '#222936', border: '#47556a', line: '#8d9eb8' }
      : { bg: '#ffffff', fg: '#242830', surface: '#f4f5f7', border: '#d6dae1', line: '#8892a2' }),
  })).replace(/@import\s+url\([^)]*\);/g, '')
    // The bundled start marker already points backwards. Reversing it again
    // puts the arrowhead behind the source node on bidirectional edges.
    .replace(/(<marker id="arrowhead-start"[^>]*orient=")auto-start-reverse"/g, '$1auto"');
  const size = /viewBox="0 0 ([0-9.]+) ([0-9.]+)"/.exec(svg);
  const width = Number(size?.[1]), height = Number(size?.[2]);
  if (!(width > 0 && height > 0 && width <= 16000 && height <= 16000) ||
      svg.length > 1500000 || /<(?:script|foreignObject|image|use|a)\b|\son\w+=|@import|url\((?!#)/i.test(svg)) {
    throw Error('Preview unavailable. View the diagram source.');
  }
  return { src: 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg), width, height };
}
