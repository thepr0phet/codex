"""Script-mode entry point for CODEX."""

import os
from threading import Thread

from codex import create_app
from codex.services.completion import run_completion_worker
from codex.services.task_schedules import run_task_schedule_worker


app = create_app()


if __name__ == "__main__":
    from waitress import serve

    completion_worker = Thread(
        target=run_completion_worker,
        args=(app.config["DATA_DIR"],),
        name="codex-completion-worker",
        daemon=True,
    )
    completion_worker.start()
    schedule_worker = Thread(
        target=run_task_schedule_worker,
        args=(app.config["DATA_DIR"],),
        name="codex-task-schedule-worker",
        daemon=True,
    )
    schedule_worker.start()
    host = os.environ.get("CODEX_HOST", app.config["BIND_HOST"])
    port = int(os.environ.get("CODEX_PORT", "5000"))
    serve(app, host=host, port=port)
