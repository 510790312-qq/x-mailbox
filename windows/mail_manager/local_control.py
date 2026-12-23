"""Local process control for the Windows package.

The PC launcher runs windowless (pythonw, no black console), so the
page needs an explicit exit: POST /api/shutdown. Only enabled when the
launcher sets XIAOPINGGUO_ALLOW_SHUTDOWN=1 (never on Android / server).
"""

import os
import threading

from flask import Blueprint, Flask, current_app, jsonify

blueprint = Blueprint("local_control", __name__)


@blueprint.post("/api/shutdown")
def shutdown():
    if os.environ.get("XIAOPINGGUO_ALLOW_SHUTDOWN") != "1":
        return jsonify(error="not available"), 404
    callback = current_app.config.get("SHUTDOWN_CALLBACK")
    if callback is None:
        callback = lambda: os._exit(0)  # noqa: E731
    # Respond first, then exit the process.
    threading.Timer(0.3, callback).start()
    return jsonify({"stopping": True})


def init_app(app: Flask) -> None:
    app.register_blueprint(blueprint)
