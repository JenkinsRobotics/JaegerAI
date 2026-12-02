"""Product identity around the released desktop; all native controls stay shared."""
import sys


def run(args):
    from jaeger_agent.ui import desktop
    from .defaults import PROJECT
    desktop.PAGES |= frozenset({
        'ai-live', 'ai-office', 'ai-agents', 'ai-work', 'ai-goals', 'ai-research', 'ai-feed',
        'ai-creator', 'ai-youtube', 'ai-studio', 'ai-media', 'ai-memory', 'ai-models',
        'ai-tools', 'ai-skills', 'ai-integrations', 'ai-droid', 'ai-chat', 'ai-settings',
        'ai-settings-settings', 'ai-models-settings', 'ai-integrations-settings',
        'ai-assignments', 'ai-logs', 'ai-roster',
    })
    if sys.platform == 'darwin':
        from .native import install_product_menu
        install_product_menu()
    desktop.main(['--port', str(args.port), '--state-dir', str(args.state_dir),
                  '--project', str(PROJECT), '--name', 'Jaeger', '--title', 'Jaeger AI', '--page', args.page])
