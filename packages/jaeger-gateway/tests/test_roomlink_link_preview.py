from jaeger_gateway.link_context import enrich_prompt_with_links


def test_malformed_port_does_not_abort_room_turn():
    prompt = 'Check `http://example.org:33418` please'
    assert enrich_prompt_with_links(prompt) == prompt
