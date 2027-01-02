// Balance the lines, then assign time by text length within each actual voice take.
// Timing is approximate when the speech engine does not supply word boundaries.
export function captionCues(text: string, fits: (line: string) => boolean) {
  const words = text.trim().split(/\s+/);
  const lines: string[] = [];
  for (const word of words) {
    const i = lines.length - 1;
    if (i >= 0 && fits(lines[i] + ' ' + word)) lines[i] += ' ' + word;
    else lines.push(word);
  }
  for (let i = lines.length - 1; i > 0; i--) {
    while (lines[i - 1].length > lines[i].length) {
      const cut = lines[i - 1].lastIndexOf(' ');
      if (cut < 0) break;
      const right = lines[i - 1].slice(cut + 1) + ' ' + lines[i];
      if (!fits(right) || right.length >= lines[i - 1].length) break;
      lines[i - 1] = lines[i - 1].slice(0, cut);
      lines[i] = right;
    }
  }
  const total = lines.join(' ').length;
  let offset = -1;
  return lines.map(line => {
    offset += line.length + 1;
    return { text: line, until: offset / total };
  });
}
