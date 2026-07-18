"""Central Flask app assembly for TextYourMac backend."""

from __future__ import annotations

from flask import Flask

from app.agent.routes import agent_bp
from app.audio.routes import audio_bp
from app.calls.routes import calls_bp
from app.common.logging import configure_logging
from app.config import SERVER_HOST, SERVER_PORT, env_bool
from app.imessage.routes import imessage_bp
from app.commands.routes import commands_bp


def create_app() -> Flask:
    """Build and configure the central backend Flask app."""
    configure_logging()
    app = Flask(__name__)
    app.register_blueprint(agent_bp)
    app.register_blueprint(audio_bp)
    app.register_blueprint(calls_bp)
    app.register_blueprint(imessage_bp)
    app.register_blueprint(commands_bp)
    return app


app = create_app()


if __name__ == "__main__":
    debug = env_bool("BACKEND_DEBUG", default=False)
    app.run(host=SERVER_HOST, port=int(SERVER_PORT), debug=debug)
