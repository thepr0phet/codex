"""Script-mode entry point for CODEX."""

import os

from codex import create_app


app = create_app()


if __name__ == "__main__":
    from waitress import serve

    host = os.environ.get("CODEX_HOST", app.config["BIND_HOST"])
    port = int(os.environ.get("CODEX_PORT", "5000"))
    serve(app, host=host, port=port)
