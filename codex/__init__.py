"""CODEX Flask application package."""

from pathlib import Path

from flask import Flask, render_template

from codex.bootstrap import bootstrap_data
from codex.config import get_data_dir


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(DATA_DIR=get_data_dir())
    if test_config is not None:
        app.config.update(test_config)
    app.config["SETUP_REQUIRED"] = bootstrap_data(Path(app.config["DATA_DIR"]))

    @app.get("/")
    def index():
        return render_template("index.html")

    return app
