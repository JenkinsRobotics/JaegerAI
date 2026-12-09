import * as THREE from "three";

type Canvas2D = OffscreenCanvas | HTMLCanvasElement;

function canvas(w: number, h: number): Canvas2D {
  return typeof OffscreenCanvas !== "undefined"
    ? new OffscreenCanvas(w, h)
    : Object.assign(document.createElement("canvas"), { width: w, height: h });
}

function texture(surface: Canvas2D) {
  const t = new THREE.CanvasTexture(surface as unknown as TexImageSource);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

export function oakTexture() {
  const c = canvas(512, 512);
  const ctx = c.getContext("2d") as CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D;
  ctx.fillStyle = "#c7a474";
  ctx.fillRect(0, 0, 512, 512);
  let seed = 723;
  const random = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  for (let i = 0; i < 2400; i++) {
    const y = random() * 512;
    ctx.strokeStyle = `rgba(${random() > 0.48 ? "87,52,24" : "245,223,171"},${0.01 + random() * 0.07})`;
    ctx.lineWidth = 0.3 + random() * 1.7;
    ctx.beginPath();
    for (let x = 0; x <= 512; x += 8) {
      const yy = y + Math.sin(x * 0.015 + y * 0.04) * (0.7 + random() * 1.5);
      if (x) ctx.lineTo(x, yy);
      else ctx.moveTo(x, yy);
    }
    ctx.stroke();
  }
  const t = texture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  return t;
}

export function screenTexture(kind: string, accent: THREE.ColorRepresentation, variant = 0) {
  const c = canvas(768, 448);
  const g = c.getContext("2d") as CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D;
  const color = kind === "coder" ? "#4bd2ed" : `#${new THREE.Color(accent).getHexString()}`;
  g.fillStyle = "#081425";
  g.fillRect(0, 0, 768, 448);
  g.fillStyle = "#243249";
  g.fillRect(0, 0, 768, 25);
  g.fillStyle = "#a9b9ce";
  g.font = "12px monospace";
  g.fillText(kind === "creator" ? "STUDIO / COLOR & EDIT" : `JAEGER / ${kind.toUpperCase()}`, 16, 17);
  for (let i = 0; i < 3; i++) {
    g.fillStyle = ["#ee8c70", "#e7c766", "#70cba0"][i];
    g.beginPath();
    g.arc(718 + i * 16, 12, 4, 0, 7);
    g.fill();
  }
  if (kind === "creator") {
    const grad = g.createLinearGradient(0, 26, 0, 275);
    grad.addColorStop(0, "#5a438b");
    grad.addColorStop(0.6, "#fdab76");
    grad.addColorStop(1, "#edbd8c");
    g.fillStyle = grad;
    g.fillRect(0, 26, 768, 250);
    g.fillStyle = "#ffe6a0";
    g.beginPath();
    g.arc(450, 149, 42, 0, 7);
    g.fill();
    for (let layer = 0; layer < 4; layer++) {
      g.fillStyle = ["#8c578b", "#624d80", "#423954", "#252e43"][layer];
      g.beginPath();
      g.moveTo(0, 276);
      for (let x = 0; x <= 768; x += 24) {
        g.lineTo(x, 195 + layer * 18 + Math.sin(x * 0.012 + layer * 3) * 24 + Math.cos(x * 0.033) * 7);
      }
      g.lineTo(768, 276);
      g.fill();
    }
    for (let row = 0; row < 6; row++) {
      for (let i = 0; i < 6; i++) {
        g.fillStyle = ["#62b79d", "#b694d3", "#659fba"][row % 3];
        g.fillRect(60 + i * 117 + (row % 2) * 15, 302 + row * 21, 105 - (i % 3) * 13, 15);
      }
    }
    g.strokeStyle = "#eac875";
    g.beginPath();
    g.moveTo(348, 285);
    g.lineTo(348, 440);
    g.stroke();
  } else if (kind === "researcher" || kind === "chief") {
    const points: [number, number][] = Array.from({ length: 18 }, (_, i) => [
      90 + ((i * 157) % 590),
      70 + ((i * 97) % 310),
    ]);
    g.strokeStyle = `${color}88`;
    g.lineWidth = 1.3;
    points.forEach((p, i) =>
      points.slice(i + 1).forEach((q, j) => {
        if ((i + j) % 3 === 0) {
          g.beginPath();
          g.moveTo(p[0], p[1]);
          g.lineTo(q[0], q[1]);
          g.stroke();
        }
      }),
    );
    for (const [x, y] of points) {
      const glow = g.createRadialGradient(x, y, 0, x, y, 22);
      glow.addColorStop(0, "#ffffff");
      glow.addColorStop(0.25, color);
      glow.addColorStop(1, "transparent");
      g.fillStyle = glow;
      g.fillRect(x - 22, y - 22, 44, 44);
    }
  } else {
    const columns = kind === "ops" || (kind === "coder" && variant === 0) ? 2 : 3;
    const rows = kind === "coder" ? 12 + variant * 3 : 20;
    for (let col = 0; col < columns; col++) {
      for (let row = 0; row < rows; row++) {
        g.fillStyle = row % 4 === 0 ? "#b394dc" : color;
        const x = 20 + col * (740 / columns) + (row % 3) * 8;
        const y = 46 + row * (360 / rows);
        g.globalAlpha = 0.65 + (row % 3) * 0.14;
        g.fillRect(
          x,
          y,
          22 + ((row * 41 + col * 17 + variant * 21) % Math.floor(610 / columns)),
          kind === "coder" ? 8 : 4,
        );
        if (row % 3 === 0) {
          g.fillStyle = "#d9e6ee";
          g.fillRect(x + 50, y, 30, 4);
        }
      }
    }
    g.globalAlpha = 1;
    if (kind === "ops") {
      g.fillStyle = "#09242d";
      g.fillRect(385, 45, 360, 370);
      for (let row = 0; row < 4; row++) {
        g.strokeStyle = color;
        g.beginPath();
        for (let x = 0; x < 340; x += 3) {
          const y = 85 + row * 90 + Math.sin(x * 0.05 + row) * 16 + Math.cos(x * 0.17) * 7;
          if (x) g.lineTo(395 + x, y);
          else g.moveTo(395 + x, y);
        }
        g.stroke();
      }
    }
  }
  return texture(c);
}

export function leafTexture() {
  const c = canvas(256, 384);
  const g = c.getContext("2d") as CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D;
  const gradient = g.createLinearGradient(0, 0, 256, 384);
  gradient.addColorStop(0, "#315d29");
  gradient.addColorStop(0.5, "#548343");
  gradient.addColorStop(1, "#234f27");
  g.fillStyle = gradient;
  g.beginPath();
  g.moveTo(128, 378);
  g.bezierCurveTo(8, 302, 2, 120, 128, 8);
  g.bezierCurveTo(254, 120, 248, 302, 128, 378);
  g.fill();
  g.globalCompositeOperation = "destination-out";
  for (const side of [-1, 1]) {
    for (let j = 0; j < 4; j++) {
      g.beginPath();
      g.ellipse(128 + side * (30 + j * 5), 90 + j * 53, 35, 8, side * -0.48, 0, Math.PI * 2);
      g.fill();
    }
  }
  g.globalCompositeOperation = "source-over";
  g.strokeStyle = "#789259";
  g.lineWidth = 2;
  g.beginPath();
  g.moveTo(128, 378);
  g.quadraticCurveTo(115, 200, 128, 18);
  g.stroke();
  g.lineWidth = 0.8;
  for (const side of [-1, 1]) {
    for (let i = 0; i < 6; i++) {
      g.beginPath();
      g.moveTo(124, 85 + i * 43);
      g.quadraticCurveTo(
        128 + side * 30,
        65 + i * 43,
        128 + side * (40 + Math.sin((i / 6) * Math.PI) * 46),
        60 + i * 43,
      );
      g.stroke();
    }
  }
  return texture(c);
}
