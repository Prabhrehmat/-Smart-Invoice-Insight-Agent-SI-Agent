"""Flask application factory and Windows entrypoint."""

from flask import Flask

from backend.config import Config
from backend.database import init_db
from backend.models.schema import db
from backend.routes.api_routes import api_bp
from backend.routes.auth_routes import auth_bp
from backend.routes.main_routes import main_bp


def create_app(config_override: dict = None) -> Flask:
    """Create and configure the Flask application."""
    Config.ensure_directories()

    template_dir = Config.BASE_DIR / "frontend" / "templates"
    static_dir = Config.BASE_DIR / "frontend" / "static"

    app = Flask(
        __name__,
        template_folder=str(template_dir),
        static_folder=str(static_dir),
    )
    app.config.from_object(Config)
    if config_override:
        app.config.update(config_override)

    db.init_app(app)
    init_db(app)

    @app.context_processor
    def inject_nav_counts():
        from backend.models.schema import Invoice
        try:
            pending_count = Invoice.query.filter(Invoice.status.in_(["NEEDS_REVIEW", "REJECTED"])).count()
            total_count = Invoice.query.count()
        except Exception:
            pending_count = 0
            total_count = 0
        return {"nav_pending_count": pending_count, "nav_total_count": total_count}

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(api_bp)

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(
        host=Config.HOST,
        port=Config.PORT,
        debug=True,
    )
