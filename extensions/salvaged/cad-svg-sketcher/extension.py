"""1:1 mm Parametric CAD SVG Sketcher extension.

Salvaged from ``sketch-of-the-day``:
- ``sketch_of_the_day.py``

Pure Python standard library implementation for JaegerAI. Generates 1:1 mm
dimensioned SVG engineering sketches (importable directly into Fusion 360,
Onshape, or FreeCAD) with horizontal/vertical/angular dimension arrows,
center marks, bolt circles, and a bottom-right title block.
"""

from __future__ import annotations

import logging
import math
import random
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class SvgCanvas:
    """Minimal 1:1 mm SVG drawing canvas (y grows downward)."""

    def __init__(self, width_mm: float, height_mm: float) -> None:
        self.w = float(width_mm)
        self.h = float(height_mm)
        self.parts: list[str] = []

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        stroke: str = "#111",
        sw: float = 1.2,
        dash: str | None = None,
    ) -> None:
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{stroke}" stroke-width="{sw}"{d}/>'
        )

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        *,
        stroke: str = "#111",
        sw: float = 1.2,
        fill: str = "none",
    ) -> None:
        self.parts.append(
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{sw}"/>'
        )

    def arc(
        self,
        cx: float,
        cy: float,
        r: float,
        a1: float,
        a2: float,
        *,
        stroke: str = "#111",
        sw: float = 1.2,
    ) -> None:
        x1 = cx + r * math.cos(math.radians(a1))
        y1 = cy + r * math.sin(math.radians(a1))
        x2 = cx + r * math.cos(math.radians(a2))
        y2 = cy + r * math.sin(math.radians(a2))
        large = 1 if abs(a2 - a1) > 180 else 0
        self.parts.append(
            f'<path d="M {x1:.2f} {y1:.2f} A {r:.2f} {r:.2f} 0 {large} 1 {x2:.2f} {y2:.2f}" '
            f'fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
        )

    def poly(
        self,
        pts: list[tuple[float, float]],
        *,
        stroke: str = "#111",
        sw: float = 1.6,
        fill: str = "none",
    ) -> None:
        p = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
        self.parts.append(
            f'<polygon points="{p}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" '
            f'stroke-linejoin="round"/>'
        )

    def text(
        self,
        x: float,
        y: float,
        s: str,
        *,
        size: float = 4.2,
        anchor: str = "middle",
        fill: str = "#111",
        rotate: float | None = None,
    ) -> None:
        tr = f' transform="rotate({rotate} {x:.2f} {y:.2f})"' if rotate else ""
        self.parts.append(
            f'<text x="{x:.2f}" y="{y:.2f}" font-family="Helvetica, Arial, sans-serif" '
            f'font-size="{size}" text-anchor="{anchor}" fill="{fill}"{tr}>{_esc(s)}</text>'
        )

    def _arrow(self, x: float, y: float, angle_deg: float, size: float = 2.2, fill: str = "#b00") -> None:
        a = math.radians(angle_deg)
        p1 = (x, y)
        p2 = (x - size * math.cos(a - 0.35), y - size * math.sin(a - 0.35))
        p3 = (x - size * math.cos(a + 0.35), y - size * math.sin(a + 0.35))
        p = " ".join(f"{px:.2f},{py:.2f}" for px, py in (p1, p2, p3))
        self.parts.append(f'<polygon points="{p}" fill="{fill}"/>')

    def dim_h(self, x1: float, x2: float, y: float, label: str | None = None) -> None:
        lbl = label if label is not None else f"{abs(x2 - x1):g}"
        self.line(x1, y, x2, y, stroke="#b00", sw=0.5)
        self._arrow(x1, y, 0)
        self._arrow(x2, y, 180)
        self.text((x1 + x2) / 2, y - 1.2, lbl, size=3.6, fill="#b00")

    def dim_v(self, y1: float, y2: float, x: float, label: str | None = None) -> None:
        lbl = label if label is not None else f"{abs(y2 - y1):g}"
        self.line(x, y1, x, y2, stroke="#b00", sw=0.5)
        self._arrow(x, y1, 90)
        self._arrow(x, y2, 270)
        self.text(x - 1.5, (y1 + y2) / 2, lbl, size=3.6, fill="#b00", anchor="end", rotate=-90)

    def dim_angle(self, cx: float, cy: float, r: float, a1: float, a2: float, label: str) -> None:
        self.arc(cx, cy, r, a1, a2, stroke="#b00", sw=0.5)
        mid = math.radians((a1 + a2) / 2)
        self.text(cx + (r + 4) * math.cos(mid), cy + (r + 4) * math.sin(mid), label, size=3.6, fill="#b00")

    def center_mark(self, cx: float, cy: float, r: float) -> None:
        e = r + 2.5
        self.line(cx - e, cy, cx + e, cy, stroke="#888", sw=0.4, dash="3,1.5")
        self.line(cx, cy - e, cx, cy + e, stroke="#888", sw=0.4, dash="3,1.5")

    def hole(self, cx: float, cy: float, diameter: float) -> None:
        self.circle(cx, cy, diameter / 2.0, sw=1.4)
        self.center_mark(cx, cy, diameter / 2.0)

    def render(self, title: str, subtitle: str) -> str:
        head = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w:g}mm" height="{self.h:g}mm" '
            f'viewBox="0 0 {self.w:g} {self.h:g}">'
            f'<rect width="{self.w:g}" height="{self.h:g}" fill="#fff"/>'
        )
        tb_w, tb_h = 78.0, 16.0
        x0, y0 = self.w - tb_w - 6.0, self.h - tb_h - 6.0
        block = (
            f'<rect x="{x0:g}" y="{y0:g}" width="{tb_w:g}" height="{tb_h:g}" fill="#fff" '
            f'stroke="#111" stroke-width="0.8"/>'
            f'<line x1="{x0:g}" y1="{y0 + tb_h / 2:g}" x2="{x0 + tb_w:g}" y2="{y0 + tb_h / 2:g}" '
            f'stroke="#111" stroke-width="0.5"/>'
            f'<text x="{x0 + 2:g}" y="{y0 + 4.6:g}" font-family="Helvetica, Arial, sans-serif" '
            f'font-size="4.4" font-weight="bold" fill="#111">{_esc(title)}</text>'
            f'<text x="{x0 + 2:g}" y="{y0 + 11:g}" font-family="Helvetica, Arial, sans-serif" '
            f'font-size="3.4" fill="#444">{_esc(subtitle)}</text>'
        )
        return head + "".join(self.parts) + block + "</svg>\n"


def _shape_l_bracket(rng: random.Random) -> tuple[Any, ...]:
    w = rng.choice([60, 70, 80, 90])
    h = rng.choice([50, 60, 70])
    t = rng.choice([6, 8, 10])
    hd = rng.choice([5, 6, 8])
    pts = [(0, 0), (w, 0), (w, t), (t, t), (t, h), (0, h)]
    holes = [(w / 2, t / 2, hd), (t / 2, h / 2, hd)]

    def dims(s: SvgCanvas, ox: float, oy: float) -> None:
        s.dim_h(ox, ox + w, oy - 8)
        s.dim_v(oy, oy + h, ox - 8)
        s.dim_h(ox, ox + t, oy + h + 8, label=f"{t}")
        s.dim_v(oy, oy + t, ox + w + 8, label=f"{t}")
        s.text(ox + w / 2, oy + t / 2 - 4, f"2x Ø{hd}", size=3.2, fill="#b00")

    return w, h, pts, holes, dims, None, {"width_mm": w, "height_mm": h, "thickness_mm": t, "hole_diameter_mm": hd}


def _shape_plate(rng: random.Random) -> tuple[Any, ...]:
    w = rng.choice([70, 80, 90, 100])
    h = rng.choice([50, 60, 70])
    hd = rng.choice([4, 5, 6])
    m = rng.choice([8, 10, 12])
    cd = rng.choice([10, 12, 14])
    pts = [(0, 0), (w, 0), (w, h), (0, h)]
    holes = [(m, m, hd), (w - m, m, hd), (m, h - m, hd), (w - m, h - m, hd), (w / 2, h / 2, cd)]

    def dims(s: SvgCanvas, ox: float, oy: float) -> None:
        s.dim_h(ox, ox + w, oy - 8)
        s.dim_v(oy, oy + h, ox - 8)
        s.dim_h(ox + m, ox + w - m, oy + h + 8, label=f"{w - 2 * m}")
        s.dim_v(oy + m, oy + h - m, ox + w + 8, label=f"{h - 2 * m}")
        s.text(ox + w / 2, oy + h / 2 - cd / 2 - 3, f"Ø{cd}", size=3.2, fill="#b00")
        s.text(ox + m, oy + m - 3, f"4x Ø{hd}", size=3.2, fill="#b00")

    return w, h, pts, holes, dims, None, {"width_mm": w, "height_mm": h, "corner_hole_mm": hd, "center_hole_mm": cd}


def _shape_spacer(rng: random.Random) -> tuple[Any, ...]:
    w = rng.choice([30, 40, 50])
    h = w
    cb_d = rng.choice([10, 12, 14])
    cb_depth = rng.choice([3, 4])
    thru = rng.choice([5, 6])
    pts = [(0, 0), (w, 0), (w, h), (0, h)]
    holes = [(w / 2, h / 2, cb_d)]

    def dims(s: SvgCanvas, ox: float, oy: float) -> None:
        s.dim_h(ox, ox + w, oy - 8)
        s.dim_v(oy, oy + h, ox - 8)
        s.text(ox + w / 2, oy + h / 2 - cb_d / 2 - 3, f"Ø{cb_d} x {cb_depth} deep, thru Ø{thru}", size=3.0, fill="#b00")
        s.circle(ox + w / 2, oy + h / 2, thru / 2, stroke="#b00", sw=0.6)

    return w, h, pts, holes, dims, None, {"width_mm": w, "height_mm": h, "counterbore_mm": cb_d, "thru_hole_mm": thru}


def _shape_channel(rng: random.Random) -> tuple[Any, ...]:
    w = rng.choice([50, 60, 70])
    h = rng.choice([30, 40, 50])
    t = rng.choice([4, 5, 6])
    hd = rng.choice([4, 5])
    pts = [(0, 0), (w, 0), (w, h), (w - t, h), (w - t, t), (t, t), (t, h), (0, h)]
    holes = [(w / 2, h - t / 2, hd)]

    def dims(s: SvgCanvas, ox: float, oy: float) -> None:
        s.dim_h(ox, ox + w, oy - 8)
        s.dim_v(oy, oy + h, ox - 8)
        s.dim_h(ox + t, ox + w - t, oy + h + 8, label=f"{w - 2 * t}")
        s.dim_v(oy + t, oy + h, ox + w + 8, label=f"{h - t}")
        s.text(ox + w / 2, oy + h - t / 2 - 3.5, f"Ø{hd}", size=3.2, fill="#b00")

    return w, h, pts, holes, dims, None, {"width_mm": w, "height_mm": h, "wall_mm": t, "hole_diameter_mm": hd}


def _shape_gusset(rng: random.Random) -> tuple[Any, ...]:
    w = rng.choice([50, 60, 70])
    h = rng.choice([40, 50, 60])
    ang = rng.choice([30, 45, 60])
    hd = rng.choice([5, 6])
    pts = [(0, 0), (w, 0), (0, h)]
    hx, hy = w * 0.3, h * 0.3
    holes = [(hx, hy, hd)]

    def dims(s: SvgCanvas, ox: float, oy: float) -> None:
        s.dim_h(ox, ox + w, oy - 8)
        s.dim_v(oy, oy + h, ox - 8)
        s.dim_angle(ox, oy, 12, 0, -ang, f"{ang}°")
        s.text(ox + hx, oy + hy - 4, f"Ø{hd}", size=3.2, fill="#b00")

    return w, h, pts, holes, dims, None, {"width_mm": w, "height_mm": h, "angle_deg": ang, "hole_diameter_mm": hd}


def _shape_flange(rng: random.Random) -> tuple[Any, ...]:
    w = rng.choice([60, 70, 80])
    h = rng.choice([40, 50])
    boss_r = rng.choice([10, 12, 15])
    hd = rng.choice([4, 5])
    n = rng.choice([3, 4])
    pts = [(0, 0), (w, 0), (w, h), (0, h)]
    bc_r = boss_r - 4
    holes = [
        (w / 2 + bc_r * math.cos(2 * math.pi * i / n - math.pi / 2),
         h / 2 + bc_r * math.sin(2 * math.pi * i / n - math.pi / 2),
         hd)
        for i in range(n)
    ]
    holes.append((w / 2, h / 2, boss_r * 2 - 6))

    def dims(s: SvgCanvas, ox: float, oy: float) -> None:
        s.dim_h(ox, ox + w, oy - 8)
        s.dim_v(oy, oy + h, ox - 8)
        s.text(ox + w / 2, oy + h / 2 + boss_r + 3, f"boss Ø{boss_r * 2}, {n}x Ø{hd} on Ø{bc_r * 4:g} B.C.", size=2.8, fill="#b00")

    def extra(s: SvgCanvas, ox: float, oy: float) -> None:
        s.circle(ox + w / 2, oy + h / 2, boss_r, sw=1.4)

    return w, h, pts, holes, dims, extra, {"width_mm": w, "height_mm": h, "boss_diameter_mm": boss_r * 2, "bolt_count": n}


def _shape_step_block(rng: random.Random) -> tuple[Any, ...]:
    w = rng.choice([60, 70, 80])
    h = rng.choice([30, 40])
    step = rng.choice([10, 12, 15])
    t = rng.choice([8, 10])
    hd = rng.choice([5, 6])
    pts = [(0, 0), (w - step, 0), (w - step, t), (w, t), (w, h), (0, h)]
    holes = [(w / 2 - step / 2, h / 2, hd), (w - step / 2, (t + h) / 2, hd)]

    def dims(s: SvgCanvas, ox: float, oy: float) -> None:
        s.dim_h(ox, ox + w, oy - 8)
        s.dim_v(oy, oy + h, ox - 8)
        s.dim_h(ox + w - step, ox + w, oy + h + 8, label=f"{step}")
        s.dim_v(oy, oy + t, ox + w + 8, label=f"{t}")
        s.text(ox + w / 2 - step / 2, oy + h / 2 - 4, f"2x Ø{hd}", size=3.2, fill="#b00")

    return w, h, pts, holes, dims, None, {"width_mm": w, "height_mm": h, "step_mm": step, "step_depth_mm": t}


TEMPLATES: dict[str, tuple[str, Callable[[random.Random], tuple[Any, ...]]]] = {
    "l_bracket": ("L-Bracket", _shape_l_bracket),
    "plate": ("Mounting Plate", _shape_plate),
    "spacer": ("Spacer Block", _shape_spacer),
    "channel": ("U-Channel", _shape_channel),
    "gusset": ("Gusset", _shape_gusset),
    "flange": ("Flange", _shape_flange),
    "step_block": ("Step Block", _shape_step_block),
}


class CadSvgSketcher:
    """Parametric 1:1 mm dimensioned SVG CAD sketch generator."""

    def list_templates(self) -> list[dict[str, str]]:
        return [{"id": key, "label": label} for key, (label, _) in TEMPLATES.items()]

    def generate(
        self,
        *,
        template: str | None = None,
        seed: int = 20261207,
        title: str | None = None,
        subtitle: str | None = None,
    ) -> dict[str, Any]:
        rng = random.Random(int(seed))
        if template:
            key = str(template).strip().lower()
            if key not in TEMPLATES:
                allowed = ", ".join(sorted(TEMPLATES))
                raise ValueError(f"Unknown CAD template {template!r}. Must be one of: {allowed}")
            label, fn = TEMPLATES[key]
        else:
            key = rng.choice(list(TEMPLATES.keys()))
            label, fn = TEMPLATES[key]

        w, h, pts, holes, dims_fn, extra_fn, params = fn(rng)
        margin = 26.0
        canvas_w = w + 2 * margin + 30.0
        canvas_h = h + 2 * margin + 26.0
        canvas = SvgCanvas(canvas_w, canvas_h)
        ox, oy = margin + 12.0, margin

        canvas.poly([(ox + x, oy + y) for x, y in pts])
        for hx, hy, hd in holes:
            canvas.hole(ox + hx, oy + hy, hd)
        if extra_fn is not None:
            extra_fn(canvas, ox, oy)
        dims_fn(canvas, ox, oy)

        resolved_title = title or f"CAD SKETCH — {label.upper()}"
        resolved_subtitle = subtitle or f"seed: {seed} · units: mm · scale 1:1"
        svg = canvas.render(resolved_title, resolved_subtitle)

        return {
            "template": key,
            "part_name": label,
            "seed": int(seed),
            "units": "mm",
            "scale": "1:1",
            "canvas_mm": {"width": canvas_w, "height": canvas_h},
            "dimensions": params,
            "hole_count": len(holes),
            "svg": svg,
        }


_SKETCHER = CadSvgSketcher()
_STATE: dict[str, Any] = {"generated": 0, "config": {}}


def _handle_generate(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    _STATE["generated"] += 1
    return _SKETCHER.generate(
        template=args.get("template"),
        seed=int(args.get("seed", _STATE["config"].get("default_seed", 20261207))),
        title=args.get("title"),
        subtitle=args.get("subtitle"),
    )


def _handle_list(_arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    return {"templates": _SKETCHER.list_templates(), "units": "mm", "scale": "1:1"}


def _on_config_change(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        _STATE["config"] = dict(payload)
    return {"connector": "cad-svg-sketcher", "default_seed": _STATE["config"].get("default_seed", 20261207)}


def register(ctx: Any) -> None:
    """Register parametric CAD SVG sketcher tools, hook, and connector slot."""
    _STATE["config"] = dict(getattr(ctx, "config", {}) or {})
    ctx.register_tool(
        "generate_cad_sketch",
        _handle_generate,
        description="Generate a 1:1 mm dimensioned SVG CAD sketch (Fusion 360 / Onshape ready) from a parametric mechanical part template.",
        parameters={
            "type": "object",
            "properties": {
                "template": {"type": "string", "description": "Template id (l_bracket, plate, spacer, channel, gusset, flange, step_block)."},
                "seed": {"type": "integer", "description": "Deterministic random seed for parametric dimensions."},
                "title": {"type": "string", "description": "Optional title-block heading."},
                "subtitle": {"type": "string", "description": "Optional title-block subtitle."},
            },
        },
        read_only=True,
    )
    ctx.register_tool(
        "list_cad_templates",
        _handle_list,
        description="List all supported parametric 1:1 mm CAD SVG part templates.",
        parameters={"type": "object", "properties": {}},
        read_only=True,
    )
    if hasattr(ctx, "on"):
        ctx.on("on_config_change", _on_config_change)
    if hasattr(ctx, "register_slot"):
        ctx.register_slot(
            "connector",
            "cad-svg-sketcher",
            _SKETCHER,
            priority=85,
            description="1:1 mm dimensioned SVG CAD sketch generator for Fusion 360 / Onshape.",
            capabilities=("svg_cad_1to1_mm", "parametric_parts", "dimensioned_drawing"),
        )


def teardown() -> None:
    """Reset in-memory generation counter and config."""
    _STATE["generated"] = 0
    _STATE["config"] = {}
