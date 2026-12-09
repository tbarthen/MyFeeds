from unittest.mock import patch, MagicMock

import pytest

from src.app.database import get_db


class MockFeedParserDict(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.__dict__ = self


@pytest.fixture
def mock_feed_fetch():
    with patch("src.app.services.feed_service.requests.get") as mock_req, \
         patch("src.app.services.feed_service.feedparser.parse") as mock_parse:
        mock_response = MagicMock(content=b"<xml></xml>", status_code=200)
        mock_response.headers = {}
        mock_req.return_value = mock_response

        parsed = MockFeedParserDict()
        parsed["feed"] = {"title": "Test Feed", "link": "https://example.com"}
        parsed["entries"] = [MockFeedParserDict({
            "id": "entry-1",
            "title": "Test Article",
            "summary": "Test summary",
            "link": "https://example.com/article"
        })]
        parsed["bozo"] = False
        mock_parse.return_value = parsed

        yield mock_req, mock_parse


class TestIndexRoute:
    def test_index_empty(self, client):
        response = client.get("/")
        assert response.status_code == 200
        assert b"MyFeeds" in response.data

    def test_index_with_feeds(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        response = client.get("/")
        assert response.status_code == 200
        assert b"Test Feed" in response.data

    def test_index_filter_by_feed(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        with app.app_context():
            db = get_db()
            feed = db.execute("SELECT id FROM feeds").fetchone()

        response = client.get(f"/?feed_id={feed['id']}")
        assert response.status_code == 200

    def test_index_unread_filter(self, client):
        response = client.get("/?unread=1")
        assert response.status_code == 200


class TestFeedRoutes:
    def test_add_feed(self, client, mock_feed_fetch):
        response = client.post(
            "/feeds/add",
            data={"url": "https://example.com/feed.xml"},
            follow_redirects=True
        )
        assert response.status_code == 200
        assert b"Test Feed" in response.data

    def test_add_feed_empty_url(self, client):
        response = client.post("/feeds/add", data={"url": ""}, follow_redirects=True)
        assert response.status_code == 200

    def test_add_feed_rejects_blocked_source(self, client, app):
        with patch("src.app.services.feed_service.requests.get") as mock_get:
            mock_get.return_value = MagicMock(status_code=202, content=b"", headers={})
            response = client.post(
                "/feeds/add",
                data={"url": "https://blocked.example.com/rss"},
                follow_redirects=True
            )
            assert response.status_code == 200
            assert b"Couldn&#39;t add this URL" in response.data or b"Couldn't add this URL" in response.data

        with app.app_context():
            cnt = get_db().execute(
                "SELECT COUNT(*) FROM feeds WHERE url = ?",
                ("https://blocked.example.com/rss",)
            ).fetchone()[0]
            assert cnt == 0

    def test_add_feed_warns_on_zero_articles(self, client, app):
        with patch("src.app.services.feed_service.requests.get") as mock_get, \
             patch("src.app.services.feed_service.feedparser.parse") as mock_parse:
            mock_get.return_value = MagicMock(status_code=200, content=b"<rss></rss>", headers={})
            parsed = MockFeedParserDict()
            parsed["feed"] = {"title": "Quiet Feed"}
            parsed["entries"] = []
            parsed["bozo"] = False
            parsed["version"] = "rss20"
            mock_parse.return_value = parsed

            response = client.post(
                "/feeds/add",
                data={"url": "https://quiet.example.com/rss"},
                follow_redirects=True
            )
            assert response.status_code == 200
            assert b"no articles came in" in response.data

    def test_refresh_feed(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        with app.app_context():
            db = get_db()
            feed = db.execute("SELECT id FROM feeds").fetchone()

        response = client.post(
            f"/feeds/{feed['id']}/refresh",
            follow_redirects=True
        )
        assert response.status_code == 200

    def test_toggle_hidden_ajax(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        with app.app_context():
            feed = get_db().execute("SELECT id FROM feeds").fetchone()

        response = client.post(
            f"/feeds/{feed['id']}/toggle-hidden",
            headers={"X-Requested-With": "XMLHttpRequest"}
        )
        assert response.status_code == 200
        assert response.json["hidden"] is True

        response = client.post(
            f"/feeds/{feed['id']}/toggle-hidden",
            headers={"X-Requested-With": "XMLHttpRequest"}
        )
        assert response.json["hidden"] is False

    def test_toggle_hidden_redirects_without_ajax(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        with app.app_context():
            feed = get_db().execute("SELECT id FROM feeds").fetchone()

        response = client.post(f"/feeds/{feed['id']}/toggle-hidden")
        assert response.status_code == 302

    def test_unsubscribe_route(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        with app.app_context():
            feed = get_db().execute("SELECT id FROM feeds").fetchone()

        response = client.post(f"/feeds/{feed['id']}/unsubscribe", follow_redirects=True)
        assert response.status_code == 200

        with app.app_context():
            row = get_db().execute(
                "SELECT unsubscribed FROM feeds WHERE id = ?", (feed["id"],)
            ).fetchone()
            assert row["unsubscribed"] == 1

    def test_resubscribe_route(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        with app.app_context():
            feed = get_db().execute("SELECT id FROM feeds").fetchone()

        client.post(f"/feeds/{feed['id']}/unsubscribe")
        response = client.post(
            "/feeds/resubscribe",
            data={"feed_ids": str(feed["id"])},
            follow_redirects=True
        )
        assert response.status_code == 200

        with app.app_context():
            row = get_db().execute(
                "SELECT unsubscribed FROM feeds WHERE id = ?", (feed["id"],)
            ).fetchone()
            assert row["unsubscribed"] == 0

    def test_delete_unsubscribed_route(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        with app.app_context():
            feed = get_db().execute("SELECT id FROM feeds").fetchone()

        client.post(f"/feeds/{feed['id']}/unsubscribe")
        response = client.post(
            "/feeds/delete-unsubscribed",
            data={"feed_ids": str(feed["id"])},
            follow_redirects=True
        )
        assert response.status_code == 200

        with app.app_context():
            assert get_db().execute(
                "SELECT COUNT(*) FROM feeds WHERE id = ?", (feed["id"],)
            ).fetchone()[0] == 0

    def test_refresh_all_feeds(self, client, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        response = client.post("/feeds/refresh-all", follow_redirects=True)
        assert response.status_code == 200

    def test_refresh_if_stale_sets_flag(self, client, app):
        response = client.post("/api/refresh-if-stale")
        assert response.status_code == 200
        assert response.json["requested"] is True

        with app.app_context():
            from src.app.services import settings_service
            assert settings_service.get_setting("refresh_requested") == "1"


class TestArticleRoutes:
    @pytest.fixture
    def article_id(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        with app.app_context():
            db = get_db()
            article = db.execute("SELECT id FROM articles").fetchone()
            return article["id"]

    def test_mark_read(self, client, article_id):
        response = client.post(f"/articles/{article_id}/read", follow_redirects=True)
        assert response.status_code == 200

    def test_mark_read_ajax(self, client, article_id):
        response = client.post(
            f"/articles/{article_id}/read",
            headers={"X-Requested-With": "XMLHttpRequest"}
        )
        assert response.status_code == 200
        assert response.json["success"] is True

    def test_mark_unread(self, client, article_id):
        response = client.post(f"/articles/{article_id}/unread", follow_redirects=True)
        assert response.status_code == 200

    def test_not_junk_exempts_and_redirects(self, client, app, article_id):
        with app.app_context():
            from src.app.services import filter_service
            filter_service.create_filter("Test", r"test", "title")

        response = client.post(f"/articles/{article_id}/not-junk")
        assert response.status_code == 302

        with app.app_context():
            db = get_db()
            row = db.execute("SELECT is_read, is_exempt FROM articles WHERE id = ?", (article_id,)).fetchone()
            assert row["is_read"] == 0
            assert row["is_exempt"] == 1
            assert db.execute("SELECT COUNT(*) as c FROM filter_matches").fetchone()["c"] == 0

    def test_not_junk_ajax(self, client, article_id):
        response = client.post(f"/articles/{article_id}/not-junk", headers={"X-Requested-With": "XMLHttpRequest"})
        assert response.status_code == 200
        assert response.get_json()["success"] is True

    def test_filtered_view_shows_matched_text(self, client, app, article_id):
        with app.app_context():
            from src.app.services import filter_service
            filter_service.create_filter("Test", r"test", "title")

        response = client.get("/filtered")
        assert response.status_code == 200
        assert b"<mark>Test</mark>" in response.data
        assert b"Not junk" in response.data
        assert f'href="/articles/{article_id}/reader"'.encode() in response.data

    def test_filtered_view_menu_offers_reader(self, client, app, article_id):
        with app.app_context():
            from src.app.services import filter_service
            filter_service.create_filter("Test", r"test", "title")

        body = client.get("/filtered").get_data(as_text=True)
        menu = body.split('class="article-menu"', 1)[1]
        assert f'href="/articles/{article_id}/reader"' in menu

    def test_reader_has_share_text_button(self, client, article_id):
        response = client.get(f"/articles/{article_id}/reader")
        assert b'class="btn-small reader-share"' in response.data

    def test_mark_all_read(self, client, article_id):
        response = client.post("/articles/mark-all-read", follow_redirects=True)
        assert response.status_code == 200

    def test_mark_all_read_with_ids(self, client, article_id):
        response = client.post(
            "/articles/mark-all-read",
            json={"article_ids": [article_id]},
            headers={"X-Requested-With": "XMLHttpRequest"}
        )
        assert response.status_code == 200
        assert response.json["success"] is True
        assert response.json["count"] == 1


class TestApiRoutes:
    def test_api_feeds(self, client, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        response = client.get("/api/feeds")
        assert response.status_code == 200

        data = response.json
        assert len(data) == 1
        assert data[0]["title"] == "Test Feed"

    def test_api_articles(self, client, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        response = client.get("/api/articles")
        assert response.status_code == 200

        data = response.json
        assert len(data) == 1
        assert data[0]["title"] == "Test Article"

    def test_api_filters_list(self, client):
        response = client.get("/api/filters")
        assert response.status_code == 200
        assert response.json == []

    def test_api_create_filter(self, client):
        response = client.post("/api/filters", json={
            "name": "Gaming",
            "pattern": "\\b(game|gaming)\\b",
            "target": "both"
        })
        assert response.status_code == 201
        data = response.json
        assert data["name"] == "Gaming"
        assert data["id"] is not None

    def test_api_create_filter_invalid(self, client):
        response = client.post("/api/filters", json={
            "name": "",
            "pattern": "test",
            "target": "both"
        })
        assert response.status_code == 400
        assert "error" in response.json

    def test_api_create_filter_bad_regex(self, client):
        response = client.post("/api/filters", json={
            "name": "Bad",
            "pattern": "[invalid",
            "target": "both"
        })
        assert response.status_code == 400

    def test_api_update_filter(self, client):
        create = client.post("/api/filters", json={
            "name": "Test",
            "pattern": "foo",
            "target": "both"
        })
        filter_id = create.json["id"]

        response = client.put(f"/api/filters/{filter_id}", json={
            "pattern": "foo|bar"
        })
        assert response.status_code == 200
        assert response.json["pattern"] == "foo|bar"

    def test_api_update_filter_not_found(self, client):
        response = client.put("/api/filters/9999", json={
            "pattern": "test"
        })
        assert response.status_code == 400

    def test_api_update_filter_no_body(self, client):
        response = client.put("/api/filters/1",
                              content_type="application/json")
        assert response.status_code == 400

    def _seed_articles(self, app):
        with app.app_context():
            db = get_db()
            feed_id = db.execute(
                "INSERT INTO feeds (url, title) VALUES (?, ?)",
                ("https://example.com/feed.xml", "Test Feed")
            ).lastrowid
            rows = [
                ("a1", "Python news", "body", 0, 0),
                ("a2", "More python", "body", 0, 0),
                ("a3", "Python read", "body", 1, 0),
                ("a4", "Python saved", "body", 0, 1),
                ("a5", "Sports", "body", 0, 0),
            ]
            for guid, title, summary, is_read, is_saved in rows:
                db.execute(
                    "INSERT INTO articles (feed_id, guid, title, summary, is_read, is_saved) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (feed_id, guid, title, summary, is_read, is_saved)
                )
            db.commit()

    def test_api_match_count(self, client, app):
        self._seed_articles(app)
        response = client.post("/api/filters/match-count",
                               json={"pattern": "python", "target": "both"})
        assert response.status_code == 200
        assert response.json["count"] == 2

    def test_api_match_count_bad_regex(self, client):
        response = client.post("/api/filters/match-count",
                               json={"pattern": "[invalid", "target": "both"})
        assert response.status_code == 400
        assert "error" in response.json

    def test_api_match_count_requires_pattern(self, client):
        response = client.post("/api/filters/match-count",
                               json={"pattern": "", "target": "both"})
        assert response.status_code == 400


class TestKeepPatternRoutes:
    def _feed_id(self, app):
        with app.app_context():
            return get_db().execute("SELECT id FROM feeds").fetchone()["id"]

    def test_set_and_clear_keep_pattern(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})
        feed_id = self._feed_id(app)

        response = client.post("/feeds/keep-pattern",
                               data={"feed_id": feed_id, "pattern": "nomatch"},
                               follow_redirects=True)
        assert b"removed 1 non-matching" in response.data
        assert b'value="nomatch"' in response.data

        response = client.post("/feeds/keep-pattern",
                               data={"feed_id": feed_id, "pattern": ""},
                               follow_redirects=True)
        assert b"Keep-only pattern cleared" in response.data

    def test_invalid_regex_flashes_error(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        response = client.post("/feeds/keep-pattern",
                               data={"feed_id": self._feed_id(app), "pattern": "(["},
                               follow_redirects=True)
        assert b"Invalid regex pattern" in response.data

    def test_missing_feed_id_flashes_error(self, client):
        response = client.post("/feeds/keep-pattern", data={"pattern": "x"},
                               follow_redirects=True)
        assert b"Pick a feed" in response.data

    def test_settings_lists_feeds_for_keep_pattern(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})

        response = client.get("/settings")
        assert b"Keep-Only Feeds" in response.data
        assert b"Test Feed" in response.data


class TestAppVersion:
    def test_api_version_returns_configured_version(self, client):
        response = client.get("/api/version")
        assert response.status_code == 200
        assert response.get_json() == {"version": "dev"}
        assert response.headers["Cache-Control"] == "no-store"

    def test_settings_shows_version_and_update_button(self, client):
        body = client.get("/settings").get_data(as_text=True)
        assert 'data-version="dev"' in body
        assert 'id="checkUpdate"' in body

    def test_static_assets_are_versioned(self, client):
        body = client.get("/settings").get_data(as_text=True)
        assert "app.js?v=dev" in body


class TestArticleTitleLinks:
    @pytest.fixture
    def article_id(self, client, app, mock_feed_fetch):
        client.post("/feeds/add", data={"url": "https://example.com/feed.xml"})
        with app.app_context():
            return get_db().execute("SELECT id FROM articles").fetchone()["id"]

    def test_title_opens_reader(self, client, article_id):
        body = client.get("/?show=all").get_data(as_text=True)
        title = body.split('class="article-title"', 1)[1].split("</h2>", 1)[0]
        assert f'href="/articles/{article_id}/reader"' in title

    def test_video_title_opens_original(self, client, app, article_id):
        with app.app_context():
            db = get_db()
            db.execute("UPDATE articles SET url = ? WHERE id = ?",
                       ("https://www.youtube.com/watch?v=abc", article_id))
            db.commit()
        body = client.get("/?show=all").get_data(as_text=True)
        title = body.split('class="article-title"', 1)[1].split("</h2>", 1)[0]
        assert 'href="https://www.youtube.com/watch?v=abc"' in title
