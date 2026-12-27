from types import SimpleNamespace as NS
from unittest.mock import Mock

from jaeger_gateway.runtime_modules import memory_wiki_service as wiki
from jaeger_gateway.runtime_modules.turn_context_builder import learned_lessons_block


def test_distinct_lessons_after_scope_filter(monkeypatch):
    monkeypatch.setattr(wiki, 'effective_project_memory_scope', lambda rt: ('project_only', 'mine'))
    monkeypatch.setattr(wiki, '_transparency_service', lambda rt: NS(list_records=lambda **kw: []))
    entries = [NS(scope='decision_log', subject=project, content=text, entry_id=str(i))
               for i, (project, text) in enumerate([('other', 'private'), ('mine', 'halted'),
                    ('mine', 'halted'), ('mine', 'second'), ('mine', 'third'), ('mine', 'fourth')])]
    rt = NS(learning=NS(recall=Mock(return_value=entries)))
    block = learned_lessons_block(rt, 'test')
    assert block.splitlines()[2:] == [f'- [decision_log] {s}' for s in ('halted', 'second', 'third')]


def test_recall_off(monkeypatch):
    monkeypatch.setattr(wiki, 'effective_project_memory_scope', lambda rt: ('off', ''))
    rt = Mock()
    assert not learned_lessons_block(rt, 'test')
    rt.learning.recall.assert_not_called()
