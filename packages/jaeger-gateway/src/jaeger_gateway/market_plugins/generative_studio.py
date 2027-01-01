"""Offline thumbnail and storyboard generation. The worker exits before releasing its lease."""

import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

FORMATS = {"thumbnail": (768, 432), "storyboard": (640, 360), "portrait": (432, 768)}
MODEL = "stabilityai/sdxl-turbo"


def _worker(spec, output):
    import torch
    from diffusers import AutoPipelineForText2Image

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    torch.set_num_threads(4)
    pipe = AutoPipelineForText2Image.from_pretrained(
        MODEL,
        local_files_only=True,
        variant="fp16",
        use_safetensors=True,
        torch_dtype=torch.float16,
        add_watermarker=False,
    ).to(device)
    pipe.enable_attention_slicing()
    image = pipe(
        prompt=spec["prompt"],
        width=spec["width"],
        height=spec["height"],
        generator=torch.Generator(device="cpu").manual_seed(spec["seed"]),
        num_inference_steps=2,
        guidance_scale=0.0,
    ).images[0]
    image.save(output, format="PNG")


def _render(spec, output):
    env = dict(
        os.environ,
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-B", __file__, str(output)],
        input=json.dumps(spec),
        text=True,
        capture_output=True,
        timeout=180,
        env=env,
        check=False,
    )
    if proc.returncode:
        reason = proc.stderr.strip().splitlines()[-1:] or [f"exit {proc.returncode}"]
        raise RuntimeError(f"Local SDXL worker failed: {reason[0][:240]}")


def _gallery(ctx):
    root = ctx.state_dir / "generated-images"
    if root.is_symlink():
        raise RuntimeError("The image directory must be inside this instance.")
    return root


def _generate(ctx, args):
    prompt = args.get("prompt")
    seed = args.get("seed", secrets.randbits(31))
    fmt = args.get("format", "thumbnail")
    if (
        not isinstance(prompt, str)
        or not 1 <= len(prompt.strip()) <= 400
        or type(seed) is not int
        or not 0 <= seed < 2**31
        or not isinstance(fmt, str)
        or fmt not in FORMATS
        or args.keys() - {"prompt", "seed", "format"}
    ):
        return {
            "ok": False,
            "error": "invalid_spec",
            "hint": "Use an original prompt (1–400 characters), a listed format and an optional 31-bit seed.",
        }
    width, height = FORMATS[fmt]
    spec = {
        "prompt": prompt.strip(),
        "format": fmt,
        "width": width,
        "height": height,
        "seed": seed,
        "model": MODEL,
    }
    try:
        with ctx.model_slot(MODEL, estimated_gb=14):
            from PIL import Image

            root = _gallery(ctx)
            root.mkdir(mode=0o700, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                image = Path(tmp) / "output.png"
                _render(spec, image)
                with Image.open(image, formats=["PNG"]) as decoded:
                    decoded.load()
                    if (
                        decoded.size != (width, height)
                        or not decoded.convert("RGB").getbbox()
                    ):
                        raise RuntimeError("Empty or incorrectly sized image.")
                result = root / f"{uuid4().hex}.png"
                metadata = image.with_suffix(".json")
                metadata.write_text(json.dumps(spec), encoding="utf-8")
                image.replace(result)
                metadata.replace(result.with_suffix(".json"))
        return {"ok": True, **spec, "path": str(result), "status": "draft"}
    except (
        OSError,
        ImportError,
        RuntimeError,
        ValueError,
        subprocess.TimeoutExpired,
    ) as exc:
        return {
            "ok": False,
            "error": str(exc)[:320],
            "hint": "Use an idle model slot, PyTorch, Diffusers, Transformers, Pillow and the cached SDXL Turbo fp16 weights.",
        }


def _history(ctx):
    try:
        root = _gallery(ctx)
        images = []
        files = [f for f in root.glob("*.json") if not f.is_symlink() and f.is_file()]
        for meta in sorted(files, key=lambda p: p.stat().st_mtime_ns, reverse=True)[
            :10
        ]:
            image = meta.with_suffix(".png")
            if (
                image.is_file()
                and not image.is_symlink()
                and meta.stat().st_size <= 4096
            ):
                spec = json.loads(meta.read_text(encoding="utf-8"))
                images.append({**spec, "path": str(image)})
        return {"ok": True, "images": images}
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        return {
            "ok": False,
            "error": str(exc)[:240],
            "hint": "Check this instance's generated-images directory.",
        }


def register(ctx):
    ctx.register_tool(
        "generate_image",
        lambda args: _generate(ctx, args),
        description="Render one original draft locally. Reuse a seed to revise a shot. Check model and asset rights before publishing.",
        parameters={
            "type": "object",
            "required": ["prompt"],
            "additionalProperties": False,
            "properties": {
                "prompt": {"type": "string", "minLength": 1, "maxLength": 400},
                "format": {"type": "string", "enum": list(FORMATS)},
                "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647},
            },
        },
    )
    ctx.register_tool(
        "image_history",
        lambda args: _history(ctx),
        read_only=True,
        description="Recall the last ten generated drafts, paths, formats, prompts and seeds.",
    )


if __name__ == "__main__":
    _worker(json.load(sys.stdin), Path(sys.argv[1]))
