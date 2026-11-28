"""Application factory and dev entry point."""

from flask import Flask

import storage.db
import web.admin
import web.api
from core.config import DEBUG, SECRET_KEY


def create_app() -> "Flask":
    """Build the Flask app and register the blueprints."""
    app = Flask(__name__, template_folder="../templates")
    app.config["SECRET_KEY"] = SECRET_KEY
    storage.db.init_db()
    app.register_blueprint(web.api.bp)
    app.register_blueprint(web.admin.bp)
    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=DEBUG)
