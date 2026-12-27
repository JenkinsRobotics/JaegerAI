from jaeger_gateway.runtime_modules.slash_catalog import expand_workflow_slash_command as expand


def test_engineering_routes():
    for verb, request in [('fix', 'fix the scrolling'), ('ship', 'deploy Nexus locally'),
                          ('audit', 'audit the gateway'), ('qa', 'please test the running app'),
                          ('debug', 'can u debug the chat?')]:
        direct = expand(f'/{verb} {request}', available_skills={})
        assert direct and direct == expand(request, available_skills={})
        assert direct[1]['workflow_command'] == '/' + verb
        assert direct[1]['read_only_turn'] == (verb in ('audit', 'qa', 'debug'))
        assert not direct[1]['force_agent_mode']
        assert direct[1]['continue_after_verify'] == (verb in ('fix', 'ship'))


def test_no_accidental_engineering():
    for text in ['Is it live?', 'How do I fix the chat?', 'fix dinner', 'ship the app to production',
                 'do not deploy Nexus locally', '`/ship`']:
        assert expand(text, available_skills={}) is None
    assert expand('/plan fix the chat', available_skills={})[1]['workflows'] == ('/plan',)


def test_cmd01_meta_questions_do_not_activate_slash_commands():
    for prompt in [
        'Explain /ship and /fix',
        'What does /audit do compared to /qa?',
        'Describe /fix and /teamwork for me',
        'Compare /ship vs /fix',
    ]:
        assert expand(prompt, available_skills={}) is None, f"Should not activate: {prompt}"


def test_cmd02_negated_local_deploy_does_not_ship():
    for prompt in [
        'Deploy Nexus to production, not locally',
        'ship the frontend without locally deploying',
        "deploy the gateway, don't locally overwrite anything",
    ]:
        assert expand(prompt, available_skills={}) is None, f"Should not ship: {prompt}"


def test_cmd03_readonly_preserved_with_teamwork():
    for prompt in ['/audit /teamwork', '/review /teamwork', '/qa /teamwork', '/plan /teamwork']:
        res = expand(prompt, available_skills={})
        assert res is not None
        assert res[1]['read_only_turn'] is True
        assert res[1]['force_agent_mode'] is False
        assert res[1]['continue_after_verify'] is False


def test_cmd04_test_and_fix_selects_fix():
    for prompt in [
        'Test the app and fix the bug',
        'please test Nexus and repair the scroll regression',
        'qa the gateway then patch the crash',
    ]:
        res = expand(prompt, available_skills={})
        assert res is not None
        assert res[1]['workflow_command'] == '/fix'
        assert res[1]['read_only_turn'] is False
        assert res[1]['continue_after_verify'] is True


def test_cmd05_symptom_reports_select_readonly_debug():
    for prompt in [
        'My chat teleports while streaming',
        'Nexus scrolling jumps when messages arrive',
        "iOS sessions don't align with Hermes",
    ]:
        res = expand(prompt, available_skills={})
        assert res is not None
        assert res[1]['workflow_command'] == '/debug'
        assert res[1]['read_only_turn'] is True
