var VISIBILITY_RELOAD_THRESHOLD_MS = 60 * 1000;
var REACHABILITY_TIMEOUT_MS = 4000;
var hiddenAt = null;

function reloadIfReachable() {
    if (navigator.onLine === false) {
        return;
    }
    var controller = new AbortController();
    var timer = setTimeout(function() { controller.abort(); }, REACHABILITY_TIMEOUT_MS);
    fetch("/health", { method: "HEAD", cache: "no-store", signal: controller.signal })
        .then(function(response) {
            clearTimeout(timer);
            if (response.ok) {
                return flushReadQueue().then(function() { location.reload(); });
            }
        })
        .catch(function() {
            clearTimeout(timer);
        });
}

window.addEventListener("pageshow", function(event) {
    if (event.persisted) {
        reloadIfReachable();
    }
});

document.addEventListener("visibilitychange", function() {
    if (document.visibilityState === "hidden") {
        hiddenAt = Date.now();
    } else if (document.visibilityState === "visible" && hiddenAt) {
        var elapsed = Date.now() - hiddenAt;
        hiddenAt = null;
        if (elapsed > VISIBILITY_RELOAD_THRESHOLD_MS) {
            reloadIfReachable();
        }
    }
});

function postAction(url) {
    return fetch(url, {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest" },
        keepalive: true
    });
}

/**
 * Read/unread changes wait in localStorage until the server confirms them, so
 * a change made while the connection is down is retried instead of lost.
 */
var READ_QUEUE_PREFIX = "pendingRead:";
var READ_SEND_TIMEOUT_MS = 10 * 1000;
var READ_RETRY_INTERVAL_MS = 15 * 1000;
var readSendsInFlight = {};

function pendingReadStates() {
    var states = {};
    try {
        Object.keys(localStorage).forEach(function(key) {
            if (key.indexOf(READ_QUEUE_PREFIX) !== 0) return;
            states[key.slice(READ_QUEUE_PREFIX.length)] = localStorage.getItem(key);
        });
    } catch (err) {
        return {};
    }
    return states;
}

function sendReadState(articleId, isRead) {
    var controller = new AbortController();
    var timer = setTimeout(function() { controller.abort(); }, READ_SEND_TIMEOUT_MS);
    return fetch("/articles/" + articleId + (isRead ? "/read" : "/unread"), {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest" },
        keepalive: true,
        redirect: "manual",
        signal: controller.signal
    }).then(function(response) {
        return response.ok;
    }).catch(function() {
        return false;
    }).then(function(confirmed) {
        clearTimeout(timer);
        return confirmed;
    });
}

function flushArticle(articleId) {
    if (readSendsInFlight[articleId]) return readSendsInFlight[articleId];
    var key = READ_QUEUE_PREFIX + articleId;
    var queued = localStorage.getItem(key);
    if (queued === null) return Promise.resolve();

    readSendsInFlight[articleId] = sendReadState(articleId, isQueuedRead(queued)).then(function(confirmed) {
        delete readSendsInFlight[articleId];
        if (localStorage.getItem(key) !== queued) return flushArticle(articleId);
        if (confirmed) localStorage.removeItem(key);
    });
    return readSendsInFlight[articleId];
}

function flushReadQueue() {
    return Promise.all(Object.keys(pendingReadStates()).map(flushArticle));
}

function isQueuedRead(queued) {
    return queued.indexOf("read:") === 0;
}

function saveReadState(articleId, isRead) {
    try {
        localStorage.setItem(READ_QUEUE_PREFIX + articleId, (isRead ? "read:" : "unread:") + Date.now());
    } catch (err) {
        sendReadState(articleId, isRead);
        return;
    }
    flushArticle(articleId);
}

window.addEventListener("online", flushReadQueue);
document.addEventListener("visibilitychange", function() {
    if (document.visibilityState === "visible") flushReadQueue();
});
setInterval(flushReadQueue, READ_RETRY_INTERVAL_MS);

fetch("/api/refresh-if-stale", { method: "POST" }).catch(function() {});

document.addEventListener("DOMContentLoaded", function() {
    // Check if we're in unread-only view (default when no param, or explicit unread=1)
    function isUnreadView() {
        return !window.location.search.includes("unread=0");
    }

    // Update sidebar unread counts after marking read/unread
    function updateUnreadCount(feedId, delta) {
        // Update the specific feed's count
        var feedRow = document.querySelector('.nav-row[data-feed-id="' + feedId + '"]');
        if (feedRow) {
            var countEl = feedRow.querySelector(".count");
            if (countEl) {
                var current = parseInt(countEl.textContent) || 0;
                var updated = Math.max(0, current + delta);
                countEl.textContent = updated;
                countEl.style.display = updated > 0 ? "" : "none";
            }
        }
        // Update "All Feeds" count
        var allRow = document.querySelector('.nav-row[data-feed-id="all"]');
        if (allRow) {
            var allCount = allRow.querySelector(".count");
            if (allCount) {
                var currentAll = parseInt(allCount.textContent) || 0;
                var updatedAll = Math.max(0, currentAll + delta);
                allCount.textContent = updatedAll;
                allCount.style.display = updatedAll > 0 ? "" : "none";
            }
        }
    }

    // Undo toast state
    var pendingUndo = null;
    var undoToast = document.getElementById("undoToast");
    var undoBtn = document.getElementById("undoBtn");
    var undoDismiss = document.getElementById("undoDismiss");
    var articleList = document.querySelector(".article-list");

    var COLLAPSE_MS = 300;
    var COLLAPSE_TRANSITION = "transform 0.3s ease-out";

    function hideArticle(articleEl) {
        if (articleEl) articleEl.classList.add("collapsed");
    }

    function followingSiblingsNearViewport(articleEl, span) {
        var limit = window.innerHeight + span;
        var siblings = [];
        var el = articleEl.nextElementSibling;
        while (el) {
            var top = el.getBoundingClientRect().top;
            if (top > limit) break;
            siblings.push({ el: el, top: top });
            el = el.nextElementSibling;
        }
        return siblings;
    }

    function currentTranslateY(el) {
        var transform = getComputedStyle(el).transform;
        return transform && transform !== "none" ? new DOMMatrixReadOnly(transform).m42 : 0;
    }

    function slideSiblingsIntoPlace(siblings) {
        var shifts = siblings.map(function(entry) {
            return entry.top - entry.el.getBoundingClientRect().top + currentTranslateY(entry.el);
        });
        var moved = [];
        siblings.forEach(function(entry, i) {
            if (!shifts[i]) return;
            entry.el.style.transition = "none";
            entry.el.style.transform = "translateY(" + shifts[i] + "px)";
            moved.push(entry.el);
        });
        if (!moved.length) return;
        moved[0].offsetHeight;
        moved.forEach(function(el) {
            el.style.transition = COLLAPSE_TRANSITION;
            el.style.transform = "";
        });
        setTimeout(function() {
            moved.forEach(function(el) {
                if (el.style.transition === COLLAPSE_TRANSITION) el.style.transition = "";
            });
        }, COLLAPSE_MS);
    }

    function collapseArticle(articleEl) {
        if (!articleEl || articleEl.classList.contains("collapsed")) return;
        var siblings = followingSiblingsNearViewport(articleEl, articleEl.offsetHeight);
        hideArticle(articleEl);
        slideSiblingsIntoPlace(siblings);
    }

    function expandArticle(articleEl) {
        if (articleEl) articleEl.classList.remove("collapsed");
    }

    function showUndoToast(articleId, feedId, articleEl) {
        // If there's a pending undo, remove that article permanently
        if (pendingUndo && pendingUndo.articleEl) {
            pendingUndo.articleEl.remove();
        }
        pendingUndo = { articleId: articleId, feedId: feedId, articleEl: articleEl };
        if (undoToast) {
            undoToast.classList.add("active");
        }
        if (articleList) {
            articleList.classList.add("has-toast");
        }
    }

    function hideUndoToast() {
        pendingUndo = null;
        if (undoToast) {
            undoToast.classList.remove("active");
        }
        if (articleList) {
            articleList.classList.remove("has-toast");
        }
    }

    // Undo button click
    if (undoBtn) {
        undoBtn.addEventListener("click", function() {
            if (!pendingUndo) return;
            var articleId = pendingUndo.articleId;
            var feedId = pendingUndo.feedId;
            var articleEl = pendingUndo.articleEl;

            saveReadState(articleId, false);
            updateUnreadCount(feedId, 1);
            if (articleEl) {
                articleEl.classList.remove("is-read");
                syncReadToggleButton(articleEl, false);
                expandArticle(articleEl);
            }
            hideUndoToast();
        });
    }

    // Dismiss button click
    if (undoDismiss) {
        undoDismiss.addEventListener("click", function() {
            if (pendingUndo && pendingUndo.articleEl) {
                pendingUndo.articleEl.remove();
            }
            hideUndoToast();
        });
    }

    function syncReadToggleButton(article, isRead) {
        var form = article.querySelector('.article-actions form[action$="/read"], .article-actions form[action$="/unread"]');
        if (!form) return;
        var btn = form.querySelector("button");
        if (btn) {
            btn.textContent = isRead ? "Mark Unread" : "Mark Read";
        }
        form.action = form.action.replace(/\/(?:un)?read$/, isRead ? "/unread" : "/read");
    }

    // Handle marking article as read with flash and undo toast
    function markAsReadWithAnimation(article) {
        var articleId = article.dataset.id;
        var feedId = article.dataset.feedId;

        article.classList.add("just-read");
        setTimeout(function() {
            article.classList.remove("just-read");
            article.classList.add("is-read");
            syncReadToggleButton(article, true);
            // Only show undo toast in unread view (article will disappear)
            // In all view, user can just swipe to mark unread again
            if (isUnreadView()) {
                collapseArticle(article);
                showUndoToast(articleId, feedId, article);
            }
        }, 400);
    }

    function setArticleRead(article, isRead) {
        updateUnreadCount(article.dataset.feedId, isRead ? -1 : 1);
        if (isRead) {
            markAsReadWithAnimation(article);
        } else {
            article.classList.remove("is-read");
            syncReadToggleButton(article, false);
        }
        saveReadState(article.dataset.id, isRead);
    }

    /** Show changes the server had not received when it rendered this page. */
    function applyPendingReadStates() {
        var states = pendingReadStates();
        document.querySelectorAll(".article-item").forEach(function(article) {
            var queued = states[article.dataset.id];
            if (!queued) return;
            var isRead = isQueuedRead(queued);
            if (article.classList.contains("is-read") === isRead) return;
            article.classList.toggle("is-read", isRead);
            syncReadToggleButton(article, isRead);
            updateUnreadCount(article.dataset.feedId, isRead ? -1 : 1);
            if (isRead && listHidesReadArticles) hideArticle(article);
        });
    }

    var unreadToggle = document.querySelector('.toolbar-group a[href*="unread=1"]');
    var listHidesReadArticles = Boolean(unreadToggle && unreadToggle.classList.contains("active"));
    applyPendingReadStates();
    flushReadQueue();

    // Mobile sidebar toggle
    const menuToggle = document.querySelector(".menu-toggle");
    const sidebarOverlay = document.querySelector(".sidebar-overlay");
    const app = document.querySelector(".app");

    function closeSidebar() {
        app.classList.remove("sidebar-open");
    }

    if (menuToggle) {
        menuToggle.addEventListener("click", function() {
            app.classList.toggle("sidebar-open");
        });
    }

    if (sidebarOverlay) {
        sidebarOverlay.addEventListener("click", closeSidebar);
    }

    // Close sidebar when clicking a nav link (mobile)
    document.querySelectorAll(".sidebar-nav a").forEach(function(link) {
        link.addEventListener("click", closeSidebar);
    });

    // Mark articles as read when clicked
    document.querySelectorAll(".article-title a, .article-open-link").forEach(function(link) {
        link.addEventListener("click", function() {
            const articleId = this.dataset.articleId;
            if (!articleId) return;

            var articleEl = document.querySelector('.article-item[data-id="' + articleId + '"]');
            if (articleEl && articleEl.classList.contains("is-read")) return;

            if (articleEl) {
                setArticleRead(articleEl, true);
            } else {
                saveReadState(articleId, true);
            }
        });
    });

    // Handle Mark Read / Mark Unread button clicks
    document.querySelectorAll('.article-actions form[action$="/read"], .article-actions form[action$="/unread"]').forEach(function(form) {
        form.addEventListener("submit", function(e) {
            var article = form.closest(".article-item");
            if (!article) return;
            e.preventDefault();
            setArticleRead(article, !/\/unread$/.test(form.action));
        });
    });

    // Swipe gestures for articles (mobile)
    var SWIPE_THRESHOLD = 50;
    var SWIPE_SAVE_THRESHOLD = 100;
    var SWIPE_DEAD_ZONE = 30;
    var SWIPE_MAX_VISUAL = 150;
    var SWIPE_FADE_DISTANCE = 200;
    var SWIPE_GLOW_DISTANCE = 100;
    var SWIPE_GLOW_MAX = 0.6;

    function findTouch(touchList, identifier) {
        for (var i = 0; i < touchList.length; i++) {
            if (touchList[i].identifier === identifier) return touchList[i];
        }
        return null;
    }

    function swipeGlow(article, diffX, dragDistance) {
        if (diffX >= 0 || article.classList.contains("is-read")) return 0;
        var progress = Math.min(dragDistance / SWIPE_GLOW_DISTANCE, 1);
        return (1 - Math.pow(1 - progress, 2)) * SWIPE_GLOW_MAX;
    }

    function setSwipeVisual(article, glowEl, diffX) {
        var dragDistance = Math.min(Math.abs(diffX), SWIPE_MAX_VISUAL) - SWIPE_DEAD_ZONE;
        var direction = diffX > 0 ? 1 : -1;
        article.style.transform = "translateX(" + (dragDistance * direction) + "px)";
        article.style.opacity = 1 - dragDistance / SWIPE_FADE_DISTANCE;
        if (glowEl) glowEl.style.opacity = swipeGlow(article, diffX, dragDistance);
    }

    function clearSwipeVisual(article, glowEl) {
        article.style.transform = "";
        article.style.opacity = "";
        if (glowEl) glowEl.style.opacity = "";
    }

    function toggleReadBySwipe(article) {
        setArticleRead(article, !article.classList.contains("is-read"));
    }

    function toggleSaveBySwipe(article) {
        article.classList.toggle("is-saved");
        var starBtn = article.querySelector(".btn-star");
        if (starBtn) {
            starBtn.classList.toggle("active");
            starBtn.textContent = starBtn.classList.contains("active") ? "★" : "☆";
        }
        var saveForm = starBtn ? starBtn.closest("form") : null;
        postAction(saveForm ? saveForm.action : "/articles/" + article.dataset.id + "/save");
    }

    document.querySelectorAll(".article-item").forEach(function(article) {
        var glowEl = article.querySelector(".swipe-glow");
        var touchStartX = 0;
        var touchStartY = 0;
        var touchCurrentX = 0;
        var activeTouchId = null;
        var isScrolling = false;
        var isDragging = false;
        var thresholdReached = false;

        function beginDrag() {
            isDragging = true;
            article.style.transition = "";
            article.classList.add("swiping");
        }

        function endDrag() {
            activeTouchId = null;
            if (!isDragging) return;
            isDragging = false;
            article.classList.remove("swiping");
            clearSwipeVisual(article, glowEl);
        }

        article.addEventListener("touchstart", function(e) {
            if (activeTouchId !== null && findTouch(e.touches, activeTouchId)) return;
            endDrag();
            var touch = e.changedTouches[0];
            activeTouchId = touch.identifier;
            touchStartX = touch.clientX;
            touchStartY = touch.clientY;
            touchCurrentX = touchStartX;
            isScrolling = false;
            thresholdReached = false;
        }, { passive: true });

        article.addEventListener("touchmove", function(e) {
            if (activeTouchId === null || isScrolling) return;
            var touch = findTouch(e.changedTouches, activeTouchId);
            if (!touch) return;
            touchCurrentX = touch.clientX;
            var diffX = touchCurrentX - touchStartX;
            var absDiffX = Math.abs(diffX);

            if (!isDragging && Math.abs(touch.clientY - touchStartY) > absDiffX) {
                isScrolling = true;
                return;
            }
            if (absDiffX <= SWIPE_DEAD_ZONE) {
                if (isDragging) clearSwipeVisual(article, glowEl);
                return;
            }
            if (!isDragging) beginDrag();
            setSwipeVisual(article, glowEl, diffX);

            if (diffX < 0 && absDiffX > SWIPE_THRESHOLD && !thresholdReached && !article.classList.contains("is-read")) {
                thresholdReached = true;
                if (navigator.vibrate) navigator.vibrate(10);
            }
        }, { passive: true });

        article.addEventListener("touchcancel", function(e) {
            if (activeTouchId === null || !findTouch(e.changedTouches, activeTouchId)) return;
            endDrag();
        });

        article.addEventListener("touchend", function(e) {
            if (activeTouchId === null || !findTouch(e.changedTouches, activeTouchId)) return;
            var completedDrag = isDragging && !isScrolling;
            endDrag();
            if (!completedDrag || !article.dataset.id) return;

            var diff = touchCurrentX - touchStartX;
            if (diff < -SWIPE_THRESHOLD) {
                toggleReadBySwipe(article);
            } else if (diff > SWIPE_SAVE_THRESHOLD) {
                toggleSaveBySwipe(article);
            }
        });
    });

    // ── Feed visibility (eye toggle) ──
    function adjustAllFeedsCount(delta) {
        var allRow = document.querySelector('.nav-row[data-feed-id="all"]');
        if (!allRow) return;
        var allCount = allRow.querySelector(".count");
        if (!allCount) return;
        var current = parseInt(allCount.textContent) || 0;
        var updated = Math.max(0, current + delta);
        allCount.textContent = updated;
        allCount.style.display = updated > 0 ? "" : "none";
    }

    document.querySelectorAll(".feed-hide-form").forEach(function(form) {
        form.addEventListener("submit", function(e) {
            e.preventDefault();
            var row = form.closest(".nav-row");
            if (!row) return;
            var wasHidden = row.classList.contains("feed-hidden");
            row.classList.toggle("feed-hidden");

            var btn = form.querySelector(".btn-eye");
            if (btn) {
                var label = wasHidden ? "Hide feed" : "Show feed";
                btn.title = label;
                btn.setAttribute("aria-label", label);
            }

            var countEl = row.querySelector(".nav-row-link .count");
            var n = countEl ? (parseInt(countEl.textContent) || 0) : 0;
            if (n > 0) adjustAllFeedsCount(wasHidden ? n : -n);

            postAction(form.action);
        });
    });

    // ── ⋮ menus (feed rows and articles) ──
    var MENU_SELECTOR = ".feed-menu, .article-menu";

    function setMenuOpen(menu, isOpen) {
        menu.classList.toggle("open", isOpen);
        var article = menu.closest(".article-item");
        if (article) article.classList.toggle("menu-open", isOpen);
        var toggle = menu.querySelector("[aria-haspopup]");
        if (toggle) toggle.setAttribute("aria-expanded", isOpen ? "true" : "false");
    }

    function closeAllMenus() {
        document.querySelectorAll(".feed-menu.open, .article-menu.open").forEach(function(menu) {
            setMenuOpen(menu, false);
        });
    }

    document.querySelectorAll(".btn-feed-menu, .article-menu .btn-kebab").forEach(function(toggle) {
        toggle.addEventListener("click", function(e) {
            e.preventDefault();
            e.stopPropagation();
            var menu = toggle.closest(MENU_SELECTOR);
            if (!menu) return;
            var willOpen = !menu.classList.contains("open");
            closeAllMenus();
            if (willOpen) setMenuOpen(menu, true);
        });
    });

    document.querySelectorAll(".article-menu .btn-add-filter").forEach(function(btn) {
        btn.addEventListener("click", function() {
            var article = btn.closest(".article-item");
            if (article) article.dispatchEvent(new CustomEvent("open-filter-sheet"));
        });
    });

    document.addEventListener("click", function() {
        closeAllMenus();
    });

    // ── Unsubscribe confirm modal ──
    var unsubModal = document.getElementById("unsubscribeFeedModal");
    if (unsubModal) {
        var unsubName = document.getElementById("unsubscribeFeedName");
        var unsubCancel = document.getElementById("unsubscribeFeedCancel");
        var unsubConfirm = document.getElementById("unsubscribeFeedConfirm");
        var pendingUnsubForm = null;

        function closeUnsubModal() {
            unsubModal.classList.remove("active");
            pendingUnsubForm = null;
        }

        document.querySelectorAll(".feed-unsub-form").forEach(function(form) {
            form.addEventListener("submit", function(e) {
                e.preventDefault();
                pendingUnsubForm = form;
                unsubName.textContent = form.dataset.feedName || "this feed";
                unsubModal.classList.add("active");
            });
        });

        unsubCancel.addEventListener("click", closeUnsubModal);
        unsubModal.addEventListener("click", function(e) {
            if (e.target === unsubModal) closeUnsubModal();
        });
        unsubConfirm.addEventListener("click", function() {
            if (pendingUnsubForm) pendingUnsubForm.submit();
        });
    }

    // ── Permanently-delete unsubscribed feeds confirm modal (Settings) ──
    var delUnsubForm = document.getElementById("unsubscribedFeedsForm");
    var delUnsubBtn = document.getElementById("deleteUnsubBtn");
    var delUnsubModal = document.getElementById("deleteUnsubModal");
    if (delUnsubForm && delUnsubBtn && delUnsubModal) {
        var delUnsubUrl = delUnsubBtn.getAttribute("formaction");
        var delUnsubCancel = document.getElementById("deleteUnsubCancel");
        var delUnsubConfirm = document.getElementById("deleteUnsubConfirm");
        var delUnsubCount = document.getElementById("deleteUnsubCount");

        delUnsubBtn.addEventListener("click", function(e) {
            var n = delUnsubForm.querySelectorAll('input[name="feed_ids"]:checked').length;
            if (n === 0) return;
            e.preventDefault();
            if (delUnsubCount) delUnsubCount.textContent = n;
            delUnsubModal.classList.add("active");
        });

        delUnsubCancel.addEventListener("click", function() {
            delUnsubModal.classList.remove("active");
        });

        delUnsubModal.addEventListener("click", function(e) {
            if (e.target === delUnsubModal) delUnsubModal.classList.remove("active");
        });

        delUnsubConfirm.addEventListener("click", function() {
            delUnsubForm.action = delUnsubUrl;
            delUnsubForm.submit();
        });
    }

    // Filter inline edit toggle
    document.querySelectorAll(".btn-edit").forEach(function(btn) {
        btn.addEventListener("click", function() {
            var filterItem = btn.closest(".filter-item");
            if (!filterItem) return;
            filterItem.querySelector(".filter-display").style.display = "none";
            filterItem.querySelector(".filter-edit-form").classList.add("active");
        });
    });

    document.querySelectorAll(".btn-cancel").forEach(function(btn) {
        btn.addEventListener("click", function() {
            var filterItem = btn.closest(".filter-item");
            if (!filterItem) return;
            filterItem.querySelector(".filter-display").style.display = "";
            filterItem.querySelector(".filter-edit-form").classList.remove("active");
        });
    });

    // Custom confirm modal for filter deletion
    var deleteModal = document.getElementById("deleteFilterModal");
    var deleteNameEl = document.getElementById("deleteFilterName");
    var deleteCancelBtn = document.getElementById("deleteFilterCancel");
    var deleteConfirmBtn = document.getElementById("deleteFilterConfirm");
    var pendingDeleteForm = null;

    function openDeleteModal(name, form) {
        pendingDeleteForm = form;
        deleteNameEl.textContent = name;
        deleteModal.classList.add("active");
    }

    function closeDeleteModal() {
        deleteModal.classList.remove("active");
        pendingDeleteForm = null;
    }

    if (deleteModal) {
        document.querySelectorAll(".delete-filter-form").forEach(function(form) {
            form.addEventListener("submit", function(e) {
                e.preventDefault();
                openDeleteModal(form.dataset.filterName, form);
            });
        });

        deleteCancelBtn.addEventListener("click", closeDeleteModal);

        deleteModal.addEventListener("click", function(e) {
            if (e.target === deleteModal) closeDeleteModal();
        });

        deleteConfirmBtn.addEventListener("click", function() {
            if (pendingDeleteForm) pendingDeleteForm.submit();
        });
    }

    // Article search functionality
    const searchInput = document.getElementById("article-search");
    const searchClear = document.querySelector(".search-clear");

    const searchForm = searchInput ? searchInput.form : null;
    const searchAllBtn = document.getElementById("searchAll");
    const serverQuery = searchForm ? searchForm.dataset.serverQuery || "" : "";

    function updateSearchAllButton() {
        if (!searchAllBtn) return;
        var query = searchInput.value.trim();
        searchAllBtn.hidden = !query || query === serverQuery;
        searchAllBtn.textContent = 'Search all articles for "' + query + '"';
    }

    function leaveServerSearch() {
        var feedField = searchForm.querySelector('input[name="feed_id"]');
        window.location.href = searchForm.action +
            (feedField ? "?feed_id=" + encodeURIComponent(feedField.value) : "");
    }

    if (searchInput) {
        searchInput.addEventListener("input", function() {
            const query = this.value.toLowerCase().trim();
            filterArticles(query);
            updateSearchAllButton();
        });

        if (searchForm) {
            searchForm.addEventListener("submit", function(e) {
                if (searchInput.value.trim()) return;
                e.preventDefault();
                if (serverQuery) leaveServerSearch();
            });
        }

        if (searchAllBtn && searchForm) {
            searchAllBtn.addEventListener("click", function() {
                searchForm.requestSubmit();
            });
        }

        if (searchClear) {
            searchClear.addEventListener("click", function() {
                if (serverQuery) {
                    leaveServerSearch();
                    return;
                }
                searchInput.value = "";
                filterArticles("");
                updateSearchAllButton();
                searchInput.focus();
            });
        }
    }

    // Intercept "Mark All Read" when search filter is active
    var markAllForm = document.querySelector('form[action*="mark-all-read"]');
    if (markAllForm && searchInput) {
        markAllForm.addEventListener("submit", function(e) {
            var query = searchInput.value.trim();
            if (!query) return;

            e.preventDefault();
            var visibleUnread = document.querySelectorAll(
                '.article-item:not(.search-hidden):not(.is-read)'
            );
            var ids = [];
            visibleUnread.forEach(function(article) {
                ids.push(parseInt(article.dataset.id));
            });
            if (ids.length === 0) return;

            fetch(markAllForm.action, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Requested-With": "XMLHttpRequest"
                },
                body: JSON.stringify({ article_ids: ids })
            }).then(function() {
                visibleUnread.forEach(function(article) {
                    updateUnreadCount(article.dataset.feedId, -1);
                    article.classList.add("is-read");
                    if (isUnreadView()) {
                        hideArticle(article);
                    }
                });
            });
        });
    }

    function escapeRegex(str) {
        return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }

    function highlightText(el, regex) {
        if (!el) return;
        if (!el.dataset.originalText) {
            el.dataset.originalText = el.textContent;
        }
        el.innerHTML = "";
        var text = el.dataset.originalText;
        var match;
        var lastIndex = 0;
        regex.lastIndex = 0;
        while ((match = regex.exec(text)) !== null) {
            el.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
            var mark = document.createElement("mark");
            mark.textContent = match[0];
            el.appendChild(mark);
            lastIndex = regex.lastIndex;
            if (!regex.global) break;
        }
        el.appendChild(document.createTextNode(text.slice(lastIndex)));
    }

    function clearHighlight(el) {
        if (!el) return;
        if (el.dataset.originalText !== undefined) {
            el.textContent = el.dataset.originalText;
            delete el.dataset.originalText;
        }
    }

    function filterArticles(query) {
        const articles = document.querySelectorAll(".article-item");
        const filterGroups = document.querySelectorAll(".filter-group");
        var regex = query ? new RegExp(escapeRegex(query), "gi") : null;

        // Filter individual articles
        articles.forEach(function(article) {
            var titleEl = article.querySelector(".article-title");
            var summaryEl = article.querySelector(".article-summary");
            var dateEl = article.querySelector(".article-date");

            if (!query) {
                article.classList.remove("search-hidden");
                clearHighlight(titleEl);
                clearHighlight(summaryEl);
                clearHighlight(dateEl);
                return;
            }

            const title = (titleEl?.textContent || "").toLowerCase();
            const summary = (summaryEl?.textContent || "").toLowerCase();
            const date = (dateEl?.textContent || "").toLowerCase();

            if (title.includes(query) || summary.includes(query) || date.includes(query)) {
                article.classList.remove("search-hidden");
                highlightText(titleEl, regex);
                highlightText(summaryEl, regex);
                highlightText(dateEl, regex);
            } else {
                article.classList.add("search-hidden");
                clearHighlight(titleEl);
                clearHighlight(summaryEl);
                clearHighlight(dateEl);
            }
        });

        // Hide filter groups if all their articles are hidden (for filtered.html)
        filterGroups.forEach(function(group) {
            const visibleArticles = group.querySelectorAll(".article-item:not(.search-hidden)");
            if (visibleArticles.length === 0 && query) {
                group.classList.add("search-hidden");
            } else {
                group.classList.remove("search-hidden");
            }
        });
    }

    if (history.length > 1) {
        document.querySelectorAll(".reader-back").forEach(function(backLink) {
            backLink.addEventListener("click", function(e) {
                e.preventDefault();
                history.back();
            });
        });
    }

    var FLOATING_BACK_VISIBLE_MS = 3000;
    var floatingBack = document.querySelector(".reader-back-float");
    var floatingBackTimer = null;
    if (floatingBack) {
        document.querySelector(".reader").addEventListener("click", toggleFloatingBack);
    }

    function hideFloatingBack() {
        clearTimeout(floatingBackTimer);
        floatingBack.classList.remove("visible");
    }

    function toggleFloatingBack(e) {
        if (e.target.closest("a, button") || !window.getSelection().isCollapsed) return;
        if (floatingBack.classList.contains("visible")) {
            hideFloatingBack();
            return;
        }
        floatingBack.classList.add("visible");
        floatingBackTimer = setTimeout(hideFloatingBack, FLOATING_BACK_VISIBLE_MS);
    }

    var shareButton = document.querySelector(".reader-share");
    if (shareButton) {
        shareButton.addEventListener("click", shareReaderText);
    }

    function readerText() {
        var title = document.querySelector(".reader-title");
        var blocks = document.querySelectorAll(".reader-body p:not(.reader-notice), .reader-body pre");
        var parts = [title ? title.textContent.trim() : ""];
        blocks.forEach(function(block) { parts.push(block.textContent.replace(/\s+$/, "")); });
        return parts.filter(Boolean).join("\n\n");
    }

    function selectReaderText() {
        var article = document.querySelector(".reader-article");
        var selection = window.getSelection();
        if (article && selection) selection.selectAllChildren(article);
    }

    function flashShareLabel(label) {
        var original = shareButton.textContent;
        shareButton.textContent = label;
        setTimeout(function() { shareButton.textContent = original; }, 1500);
    }

    function shareReaderText() {
        var text = readerText();
        selectReaderText();
        if (navigator.share) {
            navigator.share({ text: text }).catch(function(err) {
                if (err && err.name !== "AbortError") copyReaderText(text);
            });
            return;
        }
        copyReaderText(text);
    }

    function copyReaderText(text) {
        selectReaderText();
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text)
                .then(function() { flashShareLabel("Copied"); })
                .catch(function() { flashShareLabel("Selected"); });
        } else {
            flashShareLabel("Selected");
        }
    }

    var checkUpdateButton = document.getElementById("checkUpdate");
    if (checkUpdateButton) {
        checkUpdateButton.addEventListener("click", checkForUpdate);
    }

    function checkForUpdate() {
        var status = document.getElementById("updateStatus");
        var running = document.querySelector(".app-version").dataset.version;
        status.textContent = "Checking...";
        fetch("/api/version", { cache: "no-store" })
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (data.version === running) {
                    status.textContent = "Up to date.";
                    return;
                }
                status.textContent = "Updating to " + data.version + "...";
                window.location.reload();
            })
            .catch(function() { status.textContent = "Couldn't reach the server."; });
    }
});
