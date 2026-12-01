"""The faces the avatar can wear, each from its own frozen files (the character owns its look; the app never makes one).

- `jaeger`: Jaeger AI's flat face (look.json), drawn by web/src/face.
- Each pack under avatars/ (avatar/v1, copied from Jaeger Avatar): an artist-made VRM drawn by web/src/vrm, with the
  pack's own character sheet (its persona rides on each turn; the Gateway's system prompt is never changed) and voice.

`python -m jaeger_ai.interfaces.nexus.faces` checks that the packs read and that a persona never shows in the chat.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote, unquote

HERE = Path(__file__).parent
AVATARS = HERE / 'avatars'
USER_STATE_DIR = Path(os.environ.get('JAEGER_STATE_DIR') or Path.home() / '.jaeger').expanduser()
USER_AVATARS = USER_STATE_DIR / 'avatars'
USER_AVATAR_PACKS = USER_AVATARS / 'packs'
USER_LOOK = USER_STATE_DIR / 'look.json'
LOOK = HERE / 'look.json'


def _pack_search_roots() -> list[Path]:
    """Ordered roots for avatar/v1 discovery (bundled -> user packs -> optional sibling JaegerAvatar)."""
    roots: list[Path] = [AVATARS, USER_AVATAR_PACKS, USER_AVATARS]
    env_dirs = (os.environ.get('JAEGER_AVATAR_PACK_DIRS') or '').strip()
    if env_dirs:
        for raw in env_dirs.split(os.pathsep):
            if raw.strip():
                roots.append(Path(raw.strip()).expanduser())
    sibling_ja = Path.home() / 'GitHub' / 'JaegerAvatar' / 'avatars'
    if sibling_ja.is_dir():
        roots.append(sibling_ja)
    seen: set[Path] = set()
    uniq: list[Path] = []
    for r in roots:
        try:
            res = r.resolve()
        except OSError:
            continue
        if res not in seen:
            seen.add(res)
            uniq.append(res)
    return uniq


def _url_rel(folder_name: str, rel_path: Path) -> str:
    segs = [quote(folder_name, safe='')] + [quote(part, safe='') for part in rel_path.parts]
    return '/avatars/' + '/'.join(segs)


def _find_pack_media(folder: Path, root_rel: str, render: dict, exts: tuple[str, ...]) -> Path | None:
    """Resolve a concrete media file inside ``folder`` for image/gif/video packs (confined to ``folder``)."""
    folder_res = folder.resolve()
    base_dir = (folder_res / root_rel).resolve() if root_rel else folder_res
    if base_dir != folder_res and folder_res not in base_dir.parents:
        return None
    asset = str(render.get('asset') or '').strip()
    if asset:
        cand = (base_dir / asset).resolve()
        if cand.is_file() and folder_res in cand.parents and cand.suffix.lower() in exts:
            return cand.relative_to(folder_res)
    # Fallback: first matching media file under base_dir (handles clip_set packs like mochi/jaeger_sculpted)
    if base_dir.is_dir():
        for ext in exts:
            matches = sorted(p for p in base_dir.rglob(f'*{ext}') if p.is_file() and folder_res in p.resolve().parents)
            if matches:
                # Prefer idle clip when present
                idle = [p for p in matches if 'idle' in p.stem.lower()]
                chosen = idle[0] if idle else matches[0]
                return chosen.resolve().relative_to(folder_res)
    return None


def _resolve_pack_card(folder: Path, prof: dict, root_rel: str = '') -> Path | None:
    """Resolve the best preview/portrait image inside ``folder`` for card/legacy packs."""
    folder_res = folder.resolve()
    candidates: list[str] = []
    if prof.get('card'):
        candidates.append(str(prof['card']))
    candidates.extend([
        'card.png',
        'card.webp',
        'card.jpg',
        f'{root_rel}/card.png' if root_rel else '',
        f'{root_rel}/assets/card-legacy.png' if root_rel else '',
        'sources/mochi/card.png',
        'sources/mochi/assets/card-legacy.png',
        'sources/jaeger_ai/card.png',
    ])
    for rel in candidates:
        if not rel:
            continue
        cand = (folder_res / rel.lstrip('/')).resolve()
        if cand.is_file() and folder_res in cand.parents:
            return cand.relative_to(folder_res)
    return None


_MATH_RENDERERS: dict[str, str] = {
    'eve': 'eve',
    'eve.py': 'eve',
    'hal_9000': 'hal_9000',
    'hal': 'hal_9000',
    'hal.py': 'hal_9000',
    'halo': 'halo',
    'halo.py': 'halo',
    'orbs': 'orbs',
    'orbs.py': 'orbs',
    'crazy_eyes': 'crazy_eyes',
    'eyes.py': 'crazy_eyes',
}

_KIN_MOMO_PRESETS: dict[str, str] = {
    'jp01_matrix': 'matrix',
    'jp01_neon': 'emote',
    'jp01_ring': 'ring',
    'jp01_tface': 'tface',
    'momo': 'mochi_wave',
}


def persona(ch: dict) -> str:
    """The pack's character sheet as a few lines the model reads before each message while this face is worn."""
    if not ch or not ch.get('name'):
        return ''
    ident, lore = ch.get('identity') or {}, ch.get('lore') or {}
    parts = [(ch.get('prompt') or {}).get('custom_instructions') or f"You are {ch['name']}.",
             f"Role: {ident['role']}." if ident.get('role') else '',
             f"Voice: {ident['voice_tone']}." if ident.get('voice_tone') else '',
             f"Mannerisms: {'; '.join(lore['mannerisms'])}." if lore.get('mannerisms') else '']
    return ' '.join(p.strip() for p in parts if p and p.strip())


def pack(folder: Path) -> dict:
    import yaml   # PyYAML: a Jaeger AI dependency
    y = yaml.safe_load((folder / 'avatar.yaml').read_text())
    prof = (y.get('profiles') or {}).get(y.get('default_profile') or 'default') or {}
    rep = (y.get('representations') or {}).get(y.get('default_representation') or '') or {}
    render = ((rep.get('presentation') or {}).get('render') or {})
    ch = prof.get('character') or {}
    adapter = str(render.get('adapter') or '').strip()
    pack_id = str(y.get('avatar') or folder.name).strip()
    root_rel = str(rep.get('root') or '').strip('/')
    voice = (ch.get('identity') or {}).get('voice_id')
    card_rel = _resolve_pack_card(folder, prof, root_rel)
    card_url = _url_rel(folder.name, card_rel) if card_rel else None
    pack_persona = '' if pack_id in ('jaeger', 'visor_2d') else persona(ch)

    # Category 1: Core & Procedural interactive faces (driven by AvatarPerformanceDriver)
    if adapter in ('pillbot-3d', 'visor-2d', 'screen-face'):
        style = dict(render.get('style') or {})
        if not style and render.get('look_file'):
            lf = (folder / root_rel / str(render['look_file'])).resolve() if root_rel else (folder / str(render['look_file'])).resolve()
            if lf.is_file() and folder.resolve() in lf.parents:
                try:
                    loaded_look = json.loads(lf.read_text(encoding='utf-8'))
                    if isinstance(loaded_look, dict):
                        style = dict(loaded_look.get('style') or loaded_look)
                except Exception:  # noqa: BLE001
                    pass
        if not style:
            raise ValueError(f"{folder.name}: screen-face pack missing style")
        entry: dict = {
            'id': pack_id,
            'name': y.get('name') or pack_id,
            'kind': 'flat',
            'category': 'core',
            'adapter': adapter,
            'schema': y.get('schema') or 'avatar/v1',
            'version': y.get('version'),
            'about': y.get('description') or '',
            'style': style,
            'card': card_url,
            'voice': voice,
            'persona': pack_persona or None,
            'license': ch.get('license'),
        }
        if render.get('renderer'):
            entry['renderer'] = render['renderer']
        if pack_id == 'omni_core' and str(entry.get('name') or '').strip().lower() == 'jaeger':
            entry['name'] = 'Jaeger (Screen Core)'
        if pack_id == 'jaeger':
            # Deep-merge any local user look.json override onto the default Pill-Bot pack
            override = load_default_look()
            merged_style = {**style, **(override.get('style') or {})}
            entry['style'] = merged_style
            if override.get('about'):
                entry['about'] = override['about']
        return entry

    if adapter == 'math':
        asset_name = Path(str(render.get('asset') or '')).name.lower()
        proc_id = _MATH_RENDERERS.get(pack_id.lower()) or _MATH_RENDERERS.get(asset_name)
        if proc_id:
            return {
                'id': pack_id,
                'name': y.get('name') or pack_id,
                'kind': 'flat',
                'category': 'core',
                'adapter': adapter,
                'schema': y.get('schema') or 'avatar/v1',
                'version': y.get('version'),
                'about': y.get('description') or '',
                'style': {'renderer': proc_id},
                'card': card_url,
                'voice': voice,
                'persona': pack_persona or None,
                'license': ch.get('license'),
            }

    if adapter == 'nori-led':
        return {
            'id': pack_id,
            'name': y.get('name') or pack_id,
            'kind': 'flat',
            'category': 'core',
            'adapter': adapter,
            'schema': y.get('schema') or 'avatar/v1',
            'version': y.get('version'),
            'about': y.get('description') or '',
            'style': {
                'eye': 'visor',
                'mouth': 'wave',
                'tint': [115, 228, 255],
                'tint_mix': 0.65,
                'accent': [139, 124, 255],
            },
            'card': card_url,
            'voice': voice,
            'persona': pack_persona or None,
            'license': ch.get('license'),
        }

    if adapter == 'kin-momo' and pack_id.lower() in _KIN_MOMO_PRESETS:
        return {
            'id': pack_id,
            'name': y.get('name') or pack_id,
            'kind': 'flat',
            'category': 'core',
            'adapter': adapter,
            'schema': y.get('schema') or 'avatar/v1',
            'version': y.get('version'),
            'about': y.get('description') or '',
            'style': {'renderer': 'jp01', 'preset': _KIN_MOMO_PRESETS[pack_id.lower()]},
            'card': card_url,
            'voice': voice,
            'persona': pack_persona or None,
            'license': ch.get('license'),
        }

    # Category 2: 3D VRM Avatars
    if adapter == 'nori-vrm':
        asset_rel = str(render.get('asset') or '').strip('/')
        vrm_rel = Path(root_rel) / asset_rel if root_rel else Path(asset_rel)
        vrm_abs = (folder / vrm_rel).resolve()
        if not vrm_abs.is_file() or folder.resolve() not in vrm_abs.parents:
            raise ValueError(f"{folder.name}: missing VRM asset {vrm_rel}")
        return {
            'id': pack_id,
            'name': y.get('name') or pack_id,
            'kind': 'vrm',
            'category': 'vrm',
            'adapter': adapter,
            'schema': y.get('schema') or 'avatar/v1',
            'version': y.get('version'),
            'model': _url_rel(folder.name, vrm_abs.relative_to(folder.resolve())),
            'card': card_url,
            'voice': voice,
            'persona': pack_persona or None,
            'license': ch.get('license'),
        }

    # Category 3: Video & Living Portraits (video loops, animated gifs, portraits, nori-3d/anime, sprites, bitmaps)
    if adapter == 'video':
        rel_vid = _find_pack_media(folder, root_rel, render, ('.mp4', '.webm', '.mov'))
        if rel_vid is None:
            raise ValueError(f"{folder.name}: video pack has no playable video asset")
        poster_rel = card_rel or _find_pack_media(folder, root_rel, {}, ('.png', '.jpg', '.jpeg', '.webp'))
        return {
            'id': pack_id,
            'name': y.get('name') or pack_id,
            'kind': 'video',
            'category': 'living',
            'adapter': adapter,
            'schema': y.get('schema') or 'avatar/v1',
            'version': y.get('version'),
            'video': _url_rel(folder.name, rel_vid),
            'card': _url_rel(folder.name, poster_rel) if poster_rel else None,
            'voice': voice,
            'persona': pack_persona or None,
            'license': ch.get('license'),
        }

    if adapter in ('card-2d', 'image', 'gif', 'nori-3d', 'nori-anime', 'kin-momo', 'sprite', 'bitmap', 'math'):
        if adapter in ('sprite', 'bitmap', 'nori-3d', 'nori-anime', 'kin-momo', 'math'):
            # Prefer the clean portrait card.png over raw spritesheets / json bitmaps
            rel_img = card_rel or _find_pack_media(folder, root_rel, {}, ('.png', '.webp', '.jpg', '.jpeg', '.gif'))
        else:
            exts = ('.gif', '.png', '.jpg', '.jpeg', '.webp') if adapter == 'gif' else ('.png', '.jpg', '.jpeg', '.webp', '.gif')
            rel_img = _find_pack_media(folder, root_rel, render, exts) or card_rel
        if rel_img is None:
            raise ValueError(f"{folder.name}: {adapter} pack has no displayable image asset")
        return {
            'id': pack_id,
            'name': y.get('name') or pack_id,
            'kind': 'image',
            'category': 'living',
            'adapter': adapter,
            'schema': y.get('schema') or 'avatar/v1',
            'version': y.get('version'),
            'card': _url_rel(folder.name, rel_img),
            'voice': voice,
            'persona': pack_persona or None,
            'license': ch.get('license'),
        }

    raise ValueError(f"{folder.name}: unsupported avatar pack adapter {adapter!r}")


def load_default_look() -> dict:
    """Load Jaeger's built-in default look.json and deep-merge any user override from ~/.jaeger/look.json."""
    flat = json.loads(LOOK.read_text())
    if USER_LOOK.is_file():
        try:
            override = json.loads(USER_LOOK.read_text())
            if isinstance(override, dict):
                merged_style = dict(flat.get('style') or {})
                if isinstance(override.get('style'), dict):
                    merged_style.update(override['style'])
                flat = {**flat, **{k: v for k, v in override.items() if k != 'style'}, 'style': merged_style}
        except Exception:  # noqa: BLE001 — malformed user override must never break the default anchor
            pass
    return flat


CLASSIC_VISOR_FACE = {
    'id': 'visor_2d',
    'name': 'Classic Visor (2D Grille)',
    'kind': 'flat',
    'category': 'core',
    'renderer': 'screen-face/1',
    'style': {
        'eye': 'visor',
        'mouth': 'grille',
        'tint': [95, 224, 208],
        'tint_mix': 0.6,
        'accent': [129, 140, 248],
    },
}


def faces() -> list[dict]:
    discovered: dict[str, dict] = {}
    # Discover canonical avatar/v1 packs (Pill-Bot, Classic Visor, Vita, user packs, sibling JaegerAvatar)
    for root in _pack_search_roots():
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            if not d.is_dir() or not (d / 'avatar.yaml').is_file():
                continue
            try:
                item = pack(d)
                pid = str(item.get('id') or d.name)
                discovered.setdefault(pid, item)
            except Exception:  # noqa: BLE001 — skip non-renderable or malformed packs gracefully
                continue
    # Ensure default Pill-Bot and Classic Visor always appear first even if manifests are absent
    if 'jaeger' not in discovered:
        discovered['jaeger'] = {'id': 'jaeger', 'kind': 'flat', 'category': 'core', **load_default_look()}
    if 'visor_2d' not in discovered:
        discovered['visor_2d'] = dict(CLASSIC_VISOR_FACE)
    if 'truth-gate' in discovered and 'truth' in discovered and discovered['truth-gate'].get('name') == 'Truth':
        discovered['truth-gate']['name'] = 'Truth (Gate)'
    ordered = [discovered.pop('jaeger'), discovered.pop('visor_2d')]
    # Group remaining packs cleanly across the 3 consistent categories:
    # 1. core (procedural/screen faces)  2. vrm (3D rigged VRMs)  3. living (videos first, then living portraits)
    cat_rank = {'core': 0, 'vrm': 1, 'living': 2}
    kind_rank = {'flat': 0, 'vrm': 0, 'video': 0, 'image': 1}
    ordered.extend(
        sorted(
            discovered.values(),
            key=lambda f: (
                cat_rank.get(str(f.get('category')), 9),
                kind_rank.get(str(f.get('kind')), 9),
                str(f.get('name') or f.get('id')).lower(),
            ),
        )
    )
    return ordered


def file(path: str) -> Path | None:
    """A pack or user-uploaded avatar file for GET /avatars/<pack>/...: strictly inside allowed avatar roots."""
    rel = unquote(path).lstrip('/')
    if not rel.startswith('avatars/'):
        return None
    sub = rel[len('avatars/'):]
    if '..' in Path(sub).parts:
        return None
    for root in _pack_search_roots():
        try:
            cand = (root / sub).resolve()
            if cand.is_file() and root in cand.parents:
                return cand
        except OSError:
            continue
    return None


if __name__ == '__main__':
    fs = {f['id']: f for f in faces()}
    assert fs['jaeger']['kind'] == 'flat' and fs['jaeger']['style']
    v = fs['vita']
    assert v['kind'] == 'vrm' and file(v['model']) and file(v['card']), v
    assert v['voice'] == 'af_heart' and v['persona'].startswith('You are Vita'), v['persona']
    assert file('/avatars/../look.json') is None and file('/avatars/vita/../../faces.py') is None
    from .gateway import translate, unwrap, wrap   # the persona rides on the message and never shows in the chat
    w = wrap('hello', v['persona'])
    assert unwrap(w) == 'hello' and unwrap('hi') == 'hi' and wrap('x', None) == 'x'
    assert translate('run.started', {'prompt': w})[0]['text'] == 'hello'
    print('ok:', ', '.join(fs), '·', v['persona'][:80], '…')
