# Architecture

## Runtime topology

Three containers defined in `docker-compose.yml`:

- **myfeeds** — Flask web app served by gunicorn. Handles HTTP only. `SCHEDULER_ENABLED=false`.
- **scheduler** — Same image, runs `src.scheduler_runner`. Owns APScheduler and the feed-refresh job. No HTTP.
- **autoheal** — Restarts containers labeled `autoheal=true` when their healthcheck fails.

Both app containers mount the same `myfeeds-data` Docker volume holding the SQLite database. SQLite WAL mode allows concurrent readers and serializes writers with a 10-second busy timeout.

## Why the scheduler is a separate container

The web and scheduler ran in one container originally, with APScheduler's `BackgroundScheduler` inside the gunicorn worker process. During feed refresh, feedparser's XML parsing is CPU-bound and holds the GIL. The `/health` endpoint shares that process, so healthcheck requests couldn't be serviced within the 5-second timeout. After 3 failed checks, autoheal restarted the container — killing the in-progress refresh mid-flight. This happened multiple times per day.

Splitting the scheduler out means:
- The web container stays idle and responsive during refreshes, so /health always answers fast.
- The scheduler container can peg CPU for as long as it needs without tripping a healthcheck. It has its own liveness probe (a heartbeat file touched every 30 s) that measures process health, not workload load.
- A restart of one container doesn't kill work in the other.

**Do not fold these back together.** If you're tempted to simplify by merging them, re-read this section first.

## On-demand refresh on page open

The scheduled interval alone would mean a user reopening the app has to wait up to the full interval (default 30 min) to see new articles. To bridge that, the frontend fires `POST /api/refresh-if-stale` on page load; the web route writes `refresh_requested=1` to the `settings` table and returns immediately. The scheduler container polls that flag every 30 s (`check_on_demand_refresh_job`). When set, and if the last on-demand refresh was more than 5 min ago, it clears the flag and runs the same `refresh_all_feeds` path the interval job uses.

Refresh work stays in the scheduler container so the web container keeps answering `/health` — the reason for the container split still holds.

## Read state on a flaky connection

Marking an article read or unread updates the page at once and queues the change in `localStorage` (`pendingRead:<id>`) until the server confirms it. The queue in `src/static/app.js` is retried every 15 s and whenever a page loads, the app comes back to the foreground, or the browser reports it is online. A page rendered before the server got a change applies the queued state on load, so cleared articles stay cleared. A redirect to login does not count as confirmation.

## Logging

`src/app/__init__.py::_configure_logging` attaches a stdout StreamHandler to the root logger at INFO level. This ensures `logger.info(...)` calls from anywhere in the app (notably `src.app.scheduler`) reach `docker logs`. Gunicorn's own access/error logs are separate.

## Database concurrency

Both containers call `init_db` on startup, which runs idempotent migrations via `_add_column_if_missing`. Races are tolerated — the second process catches `OperationalError` on duplicate ALTER TABLE.

WAL mode is set in both `init_db` (Flask request path) and `get_db_connection` (standalone context manager for scripts).

## Saved-article preservation

`archive_saved_articles_job` runs in the scheduler container every 2 minutes and calls `archive_service.process_pending`. For up to 5 saved articles at a time it:

- Downloads the original page and extracts the article text with trafilatura into `articles.full_text`. Failures increment `extract_attempts`; after 3 attempts the article is left alone.
- Requests a Wayback Machine snapshot (`web.archive.org/save/<url>`) once and records `wayback_saved_at`.

Saving an article stays instant: the web container only flips `is_saved`. Articles saved before this feature existed are picked up automatically.

The Saved view links each title to `/articles/<id>/reader`, a phone-friendly text view; every article also has a Reader button, and its ⋮ menu offers Reader, archive.today (`/articles/<id>/archive-today`, a redirect to `archive.ph/newest/<url>`) and Add to filter. Opening an article from that menu marks it read, like tapping its title; long-press still goes straight to the filter sheet.

The PWA manifest registers MyFeeds as an Android share target (`/share`, GET, `title`/`text`/`url`). Sharing a page from Chrome opens it in the reader: a link that matches a stored article redirects to that article's reader; any other link is extracted on demand and shown without being stored. The reader's Back, Share, Archive (archive.today) and Original buttons sit in one row that stays pinned to the top while scrolling; the Wayback link is at the end of the article. Login redirects keep the query string so a shared link survives an expired session. Opening the reader for an article with no stored text extracts it on demand (10 s fetch timeout), so unsaved articles work too; only saved articles are retried in the background or sent to the Wayback Machine. It shows `full_text`, falling back to the feed's content or summary, and links to the original, archive.today (`archive.ph/newest/<url>`) and Wayback copies. Extracted text is rendered as escaped plain-text paragraphs; no fetched HTML reaches the page.
