"""Flask application factory for the ICU proofreading demo."""
from __future__ import annotations

import os

from flask import Flask

from .store import Store


def create_app(data_dir: str | None = None) -> Flask:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = data_dir or os.environ.get("DATA_DIR") or os.path.join(base_dir, "data")
    os.makedirs(data_dir, exist_ok=True)

    app = Flask(
        __name__,
        template_folder=os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates"),
        static_folder=os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"),
    )
    app.config["DATA_DIR"] = data_dir
    app.config["STORE"] = Store(os.path.join(data_dir, "store.json"))
    app.json.ensure_ascii = False

    from .routes import bp
    app.register_blueprint(bp)

    @app.get("/api")
    def api_index():
        return {
            "service": "icu-proofreader",
            "endpoints": [
                "GET /api/health",
                "GET /api/state",
                "PUT /api/current",
                "POST /api/analyze",
                "POST /api/render",
                "POST /api/revisions",
                "POST /api/revisions/<id>/accept",
                "POST /api/revisions/<id>/reject",
                "POST /api/revisions/<id>/example_render",
                "POST /api/reset",
            ],
        }

    return app
