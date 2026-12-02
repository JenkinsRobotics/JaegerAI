"""Seed a new UI workspace only. Existing user choices are never overwritten."""
from pathlib import Path
from jaeger_agent.ui.settings import Settings, save

PROJECT = Path(__file__).resolve().parent


def seed(root, gateway):
    path = Path(root) / 'operator.json'
    if path.exists():
        return
    settings = Settings()
    settings.robot_name = 'Jaeger'
    settings.avatar.library_dir = str(PROJECT / 'avatars')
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
