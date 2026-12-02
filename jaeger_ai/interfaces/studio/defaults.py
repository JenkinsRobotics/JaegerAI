"""Seed a new UI workspace and sync available avatar packs without clobbering user choices."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

from jaeger_agent.ui.settings import Settings, save

PROJECT = Path(__file__).resolve().parent


def _avatar_source_dirs() -> list[tuple[Path, bool]]:
    """Return ordered `(source_dir, overwrite_existing)` candidates containing avatar/v1 packs."""
    sources: list[tuple[Path, bool]] = []
    # 1. Built-in packs shipped inside jaeger-agent (e.g. jaeger, pill_bot)
    try:
        import jaeger_agent.ui.settings as agent_settings

        agent_avatars = Path(agent_settings.__file__).resolve().parent / 'avatars'
        if agent_avatars.is_dir():
            sources.append((agent_avatars, False))
    except Exception:  # noqa: BLE001
        pass
    # 2. JaegerAI Studio's own upgraded packs (e.g. Pill-Bot Obsidian/Pearl/Ceramic/Screen)
    studio_avatars = PROJECT / 'avatars'
    if studio_avatars.is_dir():
        sources.append((studio_avatars, True))
    # 3. JaegerAI legacy Nexus repo packs (e.g. visor_2d, vita)
    nexus_avatars = PROJECT.parent / 'nexus' / 'avatars'
    if nexus_avatars.is_dir():
        sources.append((nexus_avatars, False))
    # 4. Sibling JaegerAvatar pack repository (when checked out alongside JaegerAI)
    sibling_avatars = PROJECT.parents[3] / 'JaegerAvatar' / 'avatars'
    if sibling_avatars.is_dir():
        sources.append((sibling_avatars, False))
    # 5. User's existing custom local avatar packs
    user_packs = Path.home() / '.jaeger' / 'avatars' / 'packs'
    if user_packs.is_dir():
        sources.append((user_packs, False))
    return sources


def sync_avatar_library(root: Path) -> Path:
    """Ensure `<state_dir>/avatars` contains real pack directories from all installed avatar sources.

    jaeger-agent's AvatarView strictly verifies `root in path.resolve().parents`, so packs must live
    as real subdirectories inside `library_dir` rather than external symlinks.
    """
    target = Path(root).expanduser().resolve() / 'avatars'
    target.mkdir(parents=True, exist_ok=True)
    for src_root, overwrite in _avatar_source_dirs():
        try:
            for manifest in sorted(src_root.glob('*/avatar.yaml')):
                pack_dir = manifest.parent
                dest = target / pack_dir.name
                if dest.exists():
                    if not overwrite:
                        continue
                    # Refresh bundled pack only if source manifest is newer
                    try:
                        if (dest / 'avatar.yaml').is_file() and (
                            (dest / 'avatar.yaml').stat().st_mtime >= manifest.stat().st_mtime
                        ):
                            continue
                    except OSError:
                        pass
                    shutil.rmtree(dest, ignore_errors=True)
                shutil.copytree(pack_dir, dest, dirs_exist_ok=True)
        except OSError:
            continue
    return target


def seed(root, gateway):
    root_path = Path(root)
    avatars_dir = sync_avatar_library(root_path)
    path = root_path / 'operator.json'
    if path.exists():
        # Migrate workspaces still pinned to the minimal single-pack default folder to the synced library.
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            cur_lib = str(((raw.get('avatar') or {}).get('library_dir') or '')).strip()
            if cur_lib in {'', str(PROJECT / 'avatars')}:
                raw.setdefault('avatar', {})['library_dir'] = str(avatars_dir)
                path.write_text(json.dumps(raw, indent=2) + '\n', encoding='utf-8')
        except Exception:  # noqa: BLE001
            pass
        return
    settings = Settings()
    settings.robot_name = 'Jaeger'
    settings.avatar.library_dir = str(avatars_dir)
    settings.avatar.enabled = True
    settings.avatar.pack = 'pill_bot'
    settings.avatar.representation = 'obsidian'
    settings.appearance.menu_icon = 'pillbot'
    settings.appearance.menu_style = 'control_center'
    # Model ownership stays in the running Gateway; never load a second model.
    try:
        models = gateway.call('GET', '/v1/models')
        active = models.get('active', '')
        settings.agent.model = active if isinstance(active, str) else active.get('model', '')
    except Exception:
        pass  # An offline Gateway does not prevent opening its settings.
    settings.agent.model_path = ''
    settings.agent.max_iterations = 100
    settings.agent.max_tool_calls = 256
    settings.voice.enabled = False
    save(path, settings)
