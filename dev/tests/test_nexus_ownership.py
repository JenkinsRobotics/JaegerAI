from pathlib import Path
import ast
import re

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / 'frontend/nexus/src'
API = ROOT / 'packages/jaeger-gateway/src/jaeger_gateway'


def test_workspace_pins_round_trip_through_gateway_allowlist():
    registry = (UI / 'registry/destinations.ts').read_text()
    pins = re.findall(r"id: '([^']+)', label: '[^']+', tier: 'addon'", registry)
    keys = next(ast.literal_eval(n.value) for n in ast.parse((API / 'routes_market_sidebar.py').read_text()).body
                if isinstance(n, ast.Assign) and n.targets[0].id == 'KEYS')
    assert pins and 'work' not in pins
    assert {{'machine': 'mac', 'creative': 'creator'}.get(p, p) for p in pins} <= set(keys)


def test_home_and_work_share_sources():
    home_src = (UI / 'overview/Home.tsx').read_text()
    assert 'fetch(' not in home_src
    assert 'AvatarSlate' in home_src

    work_src = (UI / 'Work.tsx').read_text()
    assert "from './work/useWork.tsx'" in work_src and 'useWork(props)' in work_src
    hook_src = (UI / 'work/useWork.tsx').read_text()
    for module in ('work/boardRecords.tsx', 'work/boardSections.tsx'):
        assert 'fetch(' not in (UI / module).read_text()
    assert 'fetch(' not in work_src and 'fetch(' not in hook_src
    for source in ('goals', 'board', 'agents', 'digest'):
        assert f'workSources.{source}' in hook_src

    attention_src = (UI / 'chat/roster/RosterAttention.tsx').read_text()
    assert 'fetch(' not in attention_src

    for file in re.findall(r'\b[\w_]+\.py\b', (ROOT / 'docs/nexus-ownership.md').read_text()):
        assert (API / file).is_file(), file
