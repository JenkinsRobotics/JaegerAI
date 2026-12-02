"""Product-owned release checks; the Studio environment must not self-update Agent."""

from pathlib import Path
from jaeger_agent import __version__ as foundation_version
from jaeger_agent.updates import Product, UpdateManager
from jaeger_ai import __version__

ROOT = Path(__file__).resolve().parents[3]
REPOSITORY = "https://github.com/JenkinsRobotics/JaegerAI"


def product():
    return Product("Jaeger AI", "jaeger-ai", "jaeger_ai", __version__, REPOSITORY, ROOT)


def manager(app):
    if getattr(app, "product_updates", None) is None:

        def gate(on):
            if on:
                raise ValueError(
                    "Update Jaeger AI with its complete release installer, including the Gateway and pinned desktop environment."
                )

        service = UpdateManager(product(), app.root, gate=gate)
        # Studio is intentionally in another environment from the product/Gateway.
        # Updating sys.prefix here would replace the wrong application. Also ensure
        # delegated Agent routes can never offer an independent foundation upgrade.
        service.installation = "source" if (ROOT / ".git").exists() else "managed"
        service.message = (
            "Jaeger AI source checkout: update its selected release through Git, then rebuild and relaunch."
            if service.installation == "source"
            else "Jaeger AI is installed as a complete product. Download its release bundle and run its installer against the existing product environment, then relaunch. The Gateway and desktop pins must be updated together."
        )
        app.product_updates = service
    return app.product_updates


def info(app, check=False):
    service = manager(app)
    result = service.check() if check else service.info()
    result["foundation_version"] = foundation_version
    result["migration_available"] = False
    return result


def answer(app, method, path, body):
    if path == "/api/updates" and method == "GET":
        return 200, info(app)
    if path == "/api/updates/check" and method == "POST":
        return 200, info(app, check=True)
    if path == "/api/updates/preferences" and method == "POST":
        manager(app).preferences(body.get("automatic"))
        return 200, info(app)
    if path == "/api/updates/install" and method == "POST":
        # Never fall through to the dependency's installer, even for a forged request.
        raise ValueError(manager(app).message)
    return None
