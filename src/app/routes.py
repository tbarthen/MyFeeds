import hmac
from urllib.parse import urlparse

from flask import (Blueprint, abort, render_template, request, redirect, url_for,
                   jsonify, flash, Response, session, current_app)

from src.app.database import get_db
from src.app.models import Article
from src.app.services import (feed_service, article_service, filter_service, settings_service,
                              opml_service, archive_service)


bp = Blueprint("main", __name__)


@bp.route("/health")
def health():
    db = get_db()
    db.execute("SELECT 1 FROM feeds LIMIT 1")
    return "ok", 200


@bp.route("/api/version")
def app_version():
    """The version the server is running, for the in-app update check."""
    response = jsonify({"version": current_app.config["APP_VERSION"]})
    response.headers["Cache-Control"] = "no-store"
    return response


def _safe_next(next_url: str | None) -> str:
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return url_for("main.index")


@bp.route("/login", methods=["GET", "POST"])
def login():
    password = current_app.config.get("APP_PASSWORD")
    if not password:
        return redirect(url_for("main.index"))

    error = None
    if request.method == "POST":
        if hmac.compare_digest(request.form.get("password", ""), password):
            session.permanent = True
            session["authenticated"] = True
            return redirect(_safe_next(request.args.get("next")))
        error = "Incorrect password"
    return render_template("login.html", error=error)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.route("/")
def index():
    feeds = feed_service.get_all_feeds()
    feed_id = request.args.get("feed_id", type=int)
    unread_only = request.args.get("unread", "1") == "1"
    search_query = article_service.normalize_search(request.args.get("q"))

    articles = article_service.get_articles(
        feed_id=feed_id,
        unread_only=unread_only,
        search=search_query
    )

    total_unread = article_service.get_unread_count()
    saved_count = article_service.get_saved_count()
    filtered_count = filter_service.get_total_filtered_count()

    return render_template(
        "index.html",
        feeds=feeds,
        articles=articles,
        selected_feed_id=feed_id,
        unread_only=unread_only,
        total_unread=total_unread,
        saved_count=saved_count,
        filtered_count=filtered_count,
        search_query=search_query
    )


@bp.route("/feeds/add", methods=["POST"])
def add_feed():
    url = request.form.get("url", "").strip()
    if not url:
        flash("Please enter a feed URL", "error")
        return redirect(url_for("main.index"))

    feed, error = feed_service.add_feed(url)
    if error:
        if "already exists" in error.lower():
            flash(f"This feed is already in your subscriptions", "info")
        else:
            flash(f"Couldn't add this URL — {error}", "warning")
    elif article_service.get_articles(feed_id=feed.id, limit=1):
        flash(f"Added: {feed.title}", "success")
    else:
        flash(
            f"Added {feed.title}, but no articles came in — the feed may be empty or blocking readers",
            "warning"
        )
    return redirect(url_for("main.index"))


@bp.route("/feeds/<int:feed_id>/unsubscribe", methods=["POST"])
def unsubscribe_feed(feed_id: int):
    feed_service.unsubscribe_feed(feed_id)
    return redirect(request.referrer or url_for("main.index"))


@bp.route("/feeds/resubscribe", methods=["POST"])
def resubscribe_feeds():
    feed_ids = [int(fid) for fid in request.form.getlist("feed_ids") if fid.isdigit()]
    count = feed_service.resubscribe_feeds(feed_ids)
    if count > 0:
        settings_service.set_setting("refresh_requested", "1")
        flash(f"Resubscribed to {count} feed(s)", "success")
    else:
        flash("No feeds selected", "info")
    return redirect(url_for("main.settings_page"))


@bp.route("/feeds/delete-unsubscribed", methods=["POST"])
def delete_unsubscribed_feeds():
    feed_ids = [int(fid) for fid in request.form.getlist("feed_ids") if fid.isdigit()]
    count = feed_service.delete_unsubscribed_feeds(feed_ids)
    if count > 0:
        flash(f"Permanently deleted {count} feed(s)", "success")
    else:
        flash("No feeds selected", "info")
    return redirect(url_for("main.settings_page"))


@bp.route("/feeds/<int:feed_id>/toggle-hidden", methods=["POST"])
def toggle_feed_hidden(feed_id: int):
    new_state = feed_service.toggle_feed_hidden(feed_id)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": new_state is not None, "hidden": bool(new_state)})
    return redirect(request.referrer or url_for("main.index"))


@bp.route("/feeds/keep-pattern", methods=["POST"])
def set_feed_keep_pattern():
    try:
        feed_id = int(request.form.get("feed_id", ""))
    except ValueError:
        flash("Pick a feed", "error")
        return redirect(url_for("main.settings_page"))

    removed, error = feed_service.set_feed_keep_pattern(feed_id, request.form.get("pattern"))
    if error:
        flash(error, "error")
    elif request.form.get("pattern", "").strip():
        flash(f"Keep-only pattern saved; removed {removed} non-matching article(s)", "success")
    else:
        flash("Keep-only pattern cleared", "success")
    return redirect(url_for("main.settings_page"))


@bp.route("/feeds/<int:feed_id>/refresh", methods=["POST"])
def refresh_feed(feed_id: int):
    feed_service.refresh_feed(feed_id)
    return redirect(url_for("main.index", feed_id=feed_id))


@bp.route("/feeds/refresh-all", methods=["POST"])
def refresh_all_feeds():
    feed_service.refresh_all_feeds()
    return redirect(url_for("main.index"))


@bp.route("/api/refresh-if-stale", methods=["POST"])
def api_refresh_if_stale():
    settings_service.set_setting("refresh_requested", "1")
    return jsonify({"requested": True})


@bp.route("/articles/<int:article_id>/read", methods=["POST"])
def mark_read(article_id: int):
    article_service.mark_article_read(article_id, is_read=True)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": True})
    return redirect(request.referrer or url_for("main.index"))


@bp.route("/articles/<int:article_id>/unread", methods=["POST"])
def mark_unread(article_id: int):
    article_service.mark_article_read(article_id, is_read=False)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": True})
    return redirect(request.referrer or url_for("main.index"))


@bp.route("/articles/<int:article_id>/not-junk", methods=["POST"])
def not_junk(article_id: int):
    filter_service.exempt_article(article_id)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": True})
    return redirect(request.referrer or url_for("main.filtered_view"))


@bp.route("/articles/mark-all-read", methods=["POST"])
def mark_all_read():
    feed_id = request.args.get("feed_id", type=int)

    if request.is_json:
        data = request.get_json()
        article_ids = data.get("article_ids", [])
        if not isinstance(article_ids, list):
            return jsonify({"error": "article_ids must be a list"}), 400
        article_ids = [int(aid) for aid in article_ids if str(aid).isdigit()]
        count = article_service.mark_all_read(article_ids=article_ids)
        return jsonify({"success": True, "count": count})

    article_service.mark_all_read(feed_id)
    return redirect(request.referrer or url_for("main.index"))


@bp.route("/api/feeds")
def api_feeds():
    feeds = feed_service.get_all_feeds()
    return jsonify([{
        "id": f.id,
        "title": f.title,
        "url": f.url,
        "unread_count": f.unread_count,
        "fetch_error_count": f.fetch_error_count,
        "last_error": f.last_error
    } for f in feeds])


@bp.route("/api/articles")
def api_articles():
    feed_id = request.args.get("feed_id", type=int)
    unread_only = request.args.get("unread", "0") == "1"

    articles = article_service.get_articles(feed_id=feed_id, unread_only=unread_only)
    return jsonify([{
        "id": a.id,
        "title": a.title,
        "summary": a.summary,
        "url": a.url,
        "feed_title": a.feed_title,
        "published_at": a.published_at.isoformat() if a.published_at else None,
        "is_read": a.is_read,
        "is_saved": a.is_saved
    } for a in articles])


@bp.route("/filters")
def filters_page():
    filters = filter_service.get_all_filters()
    filter_counts = {f.id: filter_service.get_filter_match_count(f.id) for f in filters}
    total_unread = article_service.get_unread_count()
    saved_count = article_service.get_saved_count()
    filtered_count = filter_service.get_total_filtered_count()
    return render_template(
        "filters.html",
        filters=filters,
        filter_counts=filter_counts,
        total_unread=total_unread,
        saved_count=saved_count,
        filtered_count=filtered_count
    )


@bp.route("/filters/add", methods=["POST"])
def add_filter():
    name = request.form.get("name", "").strip()
    pattern = request.form.get("pattern", "").strip()
    target = request.form.get("target", "both")

    filter_service.create_filter(name, pattern, target)
    return redirect(url_for("main.filters_page"))


@bp.route("/filters/<int:filter_id>/edit", methods=["POST"])
def edit_filter(filter_id: int):
    name = request.form.get("name")
    pattern = request.form.get("pattern")
    target = request.form.get("target")
    is_active = request.form.get("is_active") == "1"

    filter_service.update_filter(
        filter_id,
        name=name,
        pattern=pattern,
        target=target,
        is_active=is_active
    )
    return redirect(url_for("main.filters_page", _anchor=f"filter-{filter_id}"))


@bp.route("/filters/reapply", methods=["POST"])
def reapply_filters():
    count = filter_service.reapply_all_filters()
    if count > 0:
        flash(f"Filters matched {count} article(s)", "success")
    else:
        flash("No new matches found", "info")
    return redirect(url_for("main.filters_page"))


@bp.route("/filters/<int:filter_id>/toggle", methods=["POST"])
def toggle_filter(filter_id: int):
    f = filter_service.get_filter_by_id(filter_id)
    if f:
        filter_service.update_filter(filter_id, is_active=not f.is_active)
    return redirect(url_for("main.filters_page", _anchor=f"filter-{filter_id}"))


@bp.route("/filters/<int:filter_id>/delete", methods=["POST"])
def delete_filter(filter_id: int):
    filter_service.delete_filter(filter_id)
    return redirect(url_for("main.filters_page"))


@bp.route("/filtered")
def filtered_view():
    filtered_by_rule = filter_service.get_filtered_articles_by_rule()
    total_filtered = filter_service.get_total_filtered_count()
    total_unread = article_service.get_unread_count()
    saved_count = article_service.get_saved_count()
    return render_template(
        "filtered.html",
        filtered_by_rule=filtered_by_rule,
        total_filtered=total_filtered,
        total_unread=total_unread,
        saved_count=saved_count,
        filtered_count=total_filtered
    )


@bp.route("/api/filters")
def api_filters():
    filters = filter_service.get_all_filters()
    return jsonify([{
        "id": f.id,
        "name": f.name,
        "pattern": f.pattern,
        "target": f.target,
        "is_active": f.is_active,
        "match_count": filter_service.get_filter_match_count(f.id)
    } for f in filters])


MAX_FILTER_NAME_LENGTH = 200
MAX_FILTER_PATTERN_LENGTH = 5000
VALID_FILTER_TARGETS = ("title", "summary", "both")


@bp.route("/api/filters/match-count", methods=["POST"])
def api_filter_match_count():
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    pattern = (data.get("pattern") or "").strip()
    target = data.get("target", "both")

    if not pattern:
        return jsonify({"error": "Pattern is required"}), 400
    if len(pattern) > MAX_FILTER_PATTERN_LENGTH:
        return jsonify({"error": "Pattern too long"}), 400
    if target not in VALID_FILTER_TARGETS:
        return jsonify({"error": "Invalid target"}), 400
    if not filter_service.is_valid_regex(pattern):
        return jsonify({"error": "Invalid regex pattern"}), 400

    count = filter_service.count_unread_matches(pattern, target)
    return jsonify({"count": count})


@bp.route("/api/filters", methods=["POST"])
def api_create_filter():
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    name = (data.get("name") or "").strip()
    pattern = (data.get("pattern") or "").strip()
    target = data.get("target", "both")

    if len(name) > MAX_FILTER_NAME_LENGTH:
        return jsonify({"error": "Name too long"}), 400
    if len(pattern) > MAX_FILTER_PATTERN_LENGTH:
        return jsonify({"error": "Pattern too long"}), 400

    new_filter, error = filter_service.create_filter(name, pattern, target)
    if error:
        return jsonify({"error": error}), 400

    return jsonify({
        "id": new_filter.id,
        "name": new_filter.name,
        "pattern": new_filter.pattern,
        "target": new_filter.target,
        "is_active": new_filter.is_active
    }), 201


@bp.route("/api/filters/<int:filter_id>", methods=["PUT"])
def api_update_filter(filter_id: int):
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    name = data.get("name")
    pattern = data.get("pattern")
    if name is not None and len(name) > MAX_FILTER_NAME_LENGTH:
        return jsonify({"error": "Name too long"}), 400
    if pattern is not None and len(pattern) > MAX_FILTER_PATTERN_LENGTH:
        return jsonify({"error": "Pattern too long"}), 400

    updated, error = filter_service.update_filter(
        filter_id,
        name=name,
        pattern=pattern,
        target=data.get("target"),
        is_active=data.get("is_active")
    )
    if error:
        return jsonify({"error": error}), 400

    return jsonify({
        "id": updated.id,
        "name": updated.name,
        "pattern": updated.pattern,
        "target": updated.target,
        "is_active": updated.is_active
    })


@bp.route("/articles/<int:article_id>/save", methods=["POST"])
def toggle_save(article_id: int):
    new_state = article_service.toggle_saved(article_id)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": True, "is_saved": new_state})
    return redirect(request.referrer or url_for("main.index"))


def _render_reader(article: Article):
    """Render the reader view for a stored or shared article."""
    fallback_text = archive_service.html_to_text(article.content or article.summary)
    return render_template(
        "reader.html",
        article=article,
        paragraphs=archive_service.to_paragraphs(article.full_text or fallback_text),
        extraction_state=archive_service.extraction_state(
            article.full_text, article.extract_attempts, article.is_saved
        ),
        archive_today_url=archive_service.archive_today_url(article.url) if article.url else None,
        wayback_url=archive_service.wayback_url(article.url) if article.url else None,
    )


def _shared_article(url: str, title: str | None) -> Article:
    """An unstored article for a link shared from another app, with its text extracted now."""
    return Article(
        id=None,
        feed_id=0,
        guid=url,
        title=(title or "").strip() or url,
        url=url,
        feed_title=urlparse(url).netloc,
        full_text=archive_service.extract_on_demand(url),
        extract_attempts=1,
    )


@bp.route("/articles/<int:article_id>/reader")
def read_article(article_id: int):
    article = article_service.get_article_by_id(article_id)
    if article is None:
        abort(404)

    archive_service.ensure_full_text(
        article.id, article.url, article.full_text, article.extract_attempts
    )
    return _render_reader(article_service.get_article_by_id(article_id))


@bp.route("/share")
def share():
    """Android share target: open a page shared from Chrome in the reader."""
    url = archive_service.shared_url(request.args.get("url"), request.args.get("text"))
    if url is None:
        flash("Nothing to open: the share didn't include a link.", "error")
        return redirect(url_for("main.index"))

    article = article_service.get_article_by_url(url)
    if article is not None:
        return redirect(url_for("main.read_article", article_id=article.id))
    return _render_reader(_shared_article(url, request.args.get("title")))


@bp.route("/articles/<int:article_id>/archive-today")
def open_archive_today(article_id: int):
    """Redirect to archive.today's newest snapshot of the article's original page."""
    article = article_service.get_article_by_id(article_id)
    if article is None or not article.url:
        abort(404)
    return redirect(archive_service.archive_today_url(article.url))


@bp.route("/saved")
def saved_articles():
    feeds = feed_service.get_all_feeds()
    search_query = article_service.normalize_search(request.args.get("q"))
    articles = article_service.get_articles(saved_only=True, search=search_query)
    total_unread = article_service.get_unread_count()
    saved_count = article_service.get_saved_count()
    filtered_count = filter_service.get_total_filtered_count()

    return render_template(
        "index.html",
        feeds=feeds,
        articles=articles,
        selected_feed_id=None,
        unread_only=False,
        total_unread=total_unread,
        saved_count=saved_count,
        filtered_count=filtered_count,
        view_mode="saved",
        search_query=search_query
    )


@bp.route("/settings")
def settings_page():
    settings = settings_service.get_all_settings()
    total_unread = article_service.get_unread_count()
    saved_count = article_service.get_saved_count()
    filtered_count = filter_service.get_total_filtered_count()
    unsubscribed_feeds = feed_service.get_unsubscribed_feeds()
    active_feeds = [f for f in feed_service.get_all_feeds()
                    if f.url != feed_service.UNSUBSCRIBED_FEED_URL]
    keep_pattern_feeds = feed_service.get_keep_pattern_feeds()
    return render_template(
        "settings.html",
        active_feeds=active_feeds,
        keep_pattern_feeds=keep_pattern_feeds,
        settings=settings,
        total_unread=total_unread,
        saved_count=saved_count,
        filtered_count=filtered_count,
        unsubscribed_feeds=unsubscribed_feeds
    )


@bp.route("/settings/save", methods=["POST"])
def save_settings():
    refresh_interval = request.form.get("refresh_interval", "30")
    auto_refresh = "1" if request.form.get("auto_refresh") else "0"

    try:
        interval = int(refresh_interval)
        if interval < 5:
            interval = 5
        elif interval > 1440:
            interval = 1440
    except ValueError:
        interval = 30

    settings_service.set_setting("refresh_interval_minutes", str(interval))
    settings_service.set_setting("auto_refresh_enabled", auto_refresh)

    if auto_refresh == "1":
        from src.app.scheduler import update_scheduler_interval
        update_scheduler_interval(interval)

    return redirect(url_for("main.settings_page"))


@bp.route("/settings/import-opml", methods=["POST"])
def import_opml():
    if "opml_file" not in request.files:
        flash("No file uploaded", "error")
        return redirect(url_for("main.settings_page"))

    file = request.files["opml_file"]
    if file.filename == "":
        flash("No file selected", "error")
        return redirect(url_for("main.settings_page"))

    content = file.read()
    imported, skipped, errors = opml_service.import_opml(content)

    if imported > 0:
        flash(f"Imported {imported} feed(s)", "success")
    if skipped > 0:
        flash(f"Skipped {skipped} existing feed(s)", "info")
    if errors:
        for error in errors[:5]:
            flash(error, "error")

    return redirect(url_for("main.settings_page"))


@bp.route("/feeds/export")
def export_opml():
    opml_xml = opml_service.export_opml()
    return Response(
        opml_xml,
        mimetype="application/xml",
        headers={"Content-Disposition": "attachment; filename=myfeeds.opml"}
    )
