import atexit
import logging
import os
import re
import sys
from datetime import timedelta

from flask import Flask, redirect, request, session, url_for
from markupsafe import Markup, escape
from werkzeug.exceptions import HTTPException
from src.app.database import init_db


def highlight_match(text: str | None, needle: str | None) -> Markup:
    """Escape text and wrap case-insensitive occurrences of needle in <mark>."""
    text = str(text or "")
    if not needle:
        return escape(text)
    pieces = re.split(f"({re.escape(needle)})", text, flags=re.IGNORECASE)
    return Markup("").join(
        Markup("<mark>") + escape(piece) + Markup("</mark>") if piece.lower() == needle.lower() else escape(piece)
        for piece in pieces
    )


SIGNED_NUMBER = r"(?<![\w.,]){sign}\d[\d,]*(?:\.\d+)?%?"
MARKET_MOVE_PATTERN = re.compile(
    "(?P<up>▲|" + SIGNED_NUMBER.format(sign=r"\+") + ")|(?P<down>▼|" + SIGNED_NUMBER.format(sign="[-−]") + ")"
)
MOVE_CLASSES = {"up": "move-up", "down": "move-down"}


def color_market_moves(text: str | None) -> Markup:
    """Escape text and wrap up/down arrows and signed numbers in green/red spans."""
    text = str(text or "")
    pieces: list[Markup] = []
    position = 0
    for match in MARKET_MOVE_PATTERN.finditer(text):
        pieces.append(escape(text[position:match.start()]))
        css_class = MOVE_CLASSES[match.lastgroup]
        pieces.append(Markup('<span class="{}">{}</span>').format(css_class, match.group()))
        position = match.end()
    pieces.append(escape(text[position:]))
    return Markup("").join(pieces)


VIDEO_URL_MARKERS = ("youtube.com/", "youtu.be/")


def opens_in_reader(url: str | None) -> bool:
    """Whether tapping an article should open MyFeeds' reader rather than the original page."""
    return not any(marker in (url or "") for marker in VIDEO_URL_MARKERS)


DEFAULT_APP_VERSION = "dev"
AUTH_EXEMPT_PREFIXES = ("/login", "/health", "/static/")
WEAK_SECRET_KEYS = {
    "dev-secret-key-change-in-production",
    "change-me-in-production",
    "change-me",
    "not-needed-for-scheduler",
}


def _configure_logging() -> None:
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    ))
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def create_app(config: dict | None = None) -> Flask:
    _configure_logging()

    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static"
    )

    app.config["DATABASE"] = os.environ.get("DATABASE_PATH", "myfeeds.db")
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-key-change-in-production")
    app.config["SCHEDULER_ENABLED"] = os.environ.get("SCHEDULER_ENABLED", "true").lower() == "true"
    app.config["APP_PASSWORD"] = os.environ.get("APP_PASSWORD")
    app.config["APP_VERSION"] = os.environ.get("APP_VERSION") or DEFAULT_APP_VERSION
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=365)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    if config:
        app.config.update(config)

    if app.config.get("APP_PASSWORD") and app.config["SECRET_KEY"] in WEAK_SECRET_KEYS:
        logging.getLogger(__name__).critical(
            "APP_PASSWORD is set but SECRET_KEY is a known default; "
            "session cookies are forgeable. Set a strong, unique SECRET_KEY."
        )

    init_db(app)

    @app.after_request
    def set_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "img-src 'self' https: data:; "
            "style-src 'self' 'unsafe-inline'"
        )
        return response

    @app.before_request
    def require_login():
        if not app.config.get("APP_PASSWORD"):
            return None
        if request.path.startswith(AUTH_EXEMPT_PREFIXES):
            return None
        if session.get("authenticated"):
            return None
        try:
            app.url_map.bind("").match(request.path, method=request.method)
        except HTTPException:
            return None
        next_path = request.full_path if request.query_string else request.path
        return redirect(url_for("main.login", next=next_path))

    from src.app import routes
    app.register_blueprint(routes.bp)
    app.jinja_env.filters["highlight"] = highlight_match
    app.jinja_env.filters["market_colors"] = color_market_moves
    app.jinja_env.tests["reader_article"] = opens_in_reader

    @app.context_processor
    def inject_app_version():
        return {"app_version": app.config["APP_VERSION"]}

    if app.config.get("SCHEDULER_ENABLED") and not app.config.get("TESTING"):
        from src.app.scheduler import init_scheduler, shutdown_scheduler
        init_scheduler(app)
        atexit.register(shutdown_scheduler)

    return app
