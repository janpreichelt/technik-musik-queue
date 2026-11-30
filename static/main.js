// Small enhancements without inline scripts (blocked by the Content-Security-Policy).
// Event delegation on document, so everything also works in parts replaced by the live refresh.
(function () {
    // select the whole input on focus (party key, search, copy fields)
    document.addEventListener('focusin', function (event) {
        if (event.target.matches && event.target.matches('[data-select-on-focus]')) {
            event.target.select();
        }
    });

    document.addEventListener('click', function (event) {
        // confirmation for destructive buttons
        var confirmButton = event.target.closest('[data-confirm]');
        if (confirmButton && !window.confirm(confirmButton.getAttribute('data-confirm'))) {
            event.preventDefault();
            return;
        }

        // copy buttons (redirect URI, generated passwords)
        var copyButton = event.target.closest('[data-copy]');
        if (copyButton) {
            copy(copyButton);
        }
    });

    function copy(button) {
        var label = button.textContent;
        var done = function () {
            button.textContent = 'Kopiert';
            setTimeout(function () { button.textContent = label; }, 1500);
        };
        // navigator.clipboard only exists on https and 127.0.0.1, fall back to the old way
        var fallback = function () {
            var input = button.parentElement.querySelector('input');
            if (input) {
                input.select();
                if (document.execCommand('copy')) { done(); }
            }
        };
        if (navigator.clipboard) {
            navigator.clipboard.writeText(button.getAttribute('data-copy')).then(done, fallback);
        } else {
            fallback();
        }
    }

    // Enter submits, Shift+Enter makes a new line (in multi-line fields).
    // Single-line inputs already submit on Enter in every browser; this makes it consistent for
    // textareas and makes sure Enter while typing with an IME (e.g. emoji/umlaut picker on phones)
    // doesn't submit half a word.
    document.addEventListener('keydown', function (event) {
        if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229) {
            return;
        }
        var field = event.target;
        var form = field.form;
        if (!form || field.tagName !== 'TEXTAREA') {
            return;
        }
        if (event.shiftKey) {
            return; // new line
        }
        event.preventDefault();
        if (form.reportValidity()) {
            form.requestSubmit();
        }
    });

    // prevent double submits (e.g. wishing the same song twice by tapping fast)
    document.addEventListener('submit', function (event) {
        if (event.defaultPrevented || (event.target.method || '').toLowerCase() !== 'post' ||
                event.target.hasAttribute('data-optimistic-vote')) {
            return;
        }
        event.target.querySelectorAll('button[type="submit"]').forEach(function (button) {
            setTimeout(function () { button.disabled = true; }, 0);
        });
    });

    // buttons disabled by the double submit protection stay disabled when going back in the browser
    window.addEventListener('pageshow', function () {
        document.querySelectorAll('button[disabled]').forEach(function (button) { button.disabled = false; });
        restoreSearchResults();
    });

    // skeleton rows when a search takes longer than ~300 ms (the next page is rendered by the
    // server; until it arrives, placeholder rows show where the results will be)
    var SKELETON_DELAY = 300;
    var skeletonTimer = null;
    var replacedResults = null;

    document.addEventListener('submit', function (event) {
        var form = event.target;
        var template = document.getElementById('search-skeleton');
        if (event.defaultPrevented || !template || !form.classList.contains('search')) {
            return;
        }
        clearTimeout(skeletonTimer);
        skeletonTimer = setTimeout(function () {
            var skeleton = template.content.firstElementChild.cloneNode(true);
            skeleton.setAttribute('data-skeleton', '');
            var current = document.querySelector('.search_results:not([data-skeleton])');
            if (current) {
                replacedResults = current;
                current.replaceWith(skeleton);
            } else {
                form.after(skeleton);
            }
        }, SKELETON_DELAY);
    });

    // back/forward cache: show the page as it was, not the skeleton
    function restoreSearchResults() {
        clearTimeout(skeletonTimer);
        var skeleton = document.querySelector('[data-skeleton]');
        if (skeleton) {
            if (replacedResults) {
                skeleton.replaceWith(replacedResults);
            } else {
                skeleton.remove();
            }
        }
        replacedResults = null;
    }

    // -----------------------------------------------------------------------
    // toasts: short messages at the bottom, optionally with one action (e.g. "Rückgängig").
    // role="status" so screen readers announce them without moving focus.
    // -----------------------------------------------------------------------
    var toastTimer = null;

    function showToast(message, options) {
        options = options || {};
        var old = document.querySelector('.toast');
        if (old) {
            old.remove();
        }
        clearTimeout(toastTimer);
        var toast = document.createElement('div');
        toast.className = 'toast' + (options.error ? ' toast_error' : '');
        toast.setAttribute('role', 'status');
        var text = document.createElement('span');
        text.textContent = message;
        toast.append(text);
        var close = function () {
            clearTimeout(toastTimer);
            toast.remove();
        };
        if (options.actionLabel) {
            var action = document.createElement('button');
            action.type = 'button';
            action.className = 'toast_action';
            action.textContent = options.actionLabel;
            action.addEventListener('click', function () {
                close();
                options.onAction();
            });
            toast.append(action);
        }
        document.body.append(toast);
        toastTimer = setTimeout(function () {
            close();
            if (options.onTimeout) {
                options.onTimeout();
            }
        }, options.timeout || 4000);
        return close;
    }

    // ask the live refresh for an update right away (e.g. after a vote changed the order)
    function refreshLiveNow() {
        document.dispatchEvent(new Event('live:check-now'));
    }

    // -----------------------------------------------------------------------
    // optimistic votes: the button changes right away, the request runs in the background and the
    // change is rolled back with a message if it fails. The request says which state it wants
    // ("want"), so a retry can't flip the vote twice. Without JS the form still works as before.
    // -----------------------------------------------------------------------
    document.addEventListener('submit', function (event) {
        var form = event.target;
        if (!form.hasAttribute('data-optimistic-vote') || !window.fetch) {
            return;
        }
        event.preventDefault();
        var button = form.querySelector('.vote');
        var number = button.querySelector('.vote_number');
        var before = {voted: button.classList.contains('voted'), votes: parseInt(number.textContent, 10) || 0};
        var wanted = !before.voted;
        var sequence = (parseInt(button.getAttribute('data-sequence'), 10) || 0) + 1;
        button.setAttribute('data-sequence', sequence);
        showVote(button, wanted, Math.max(before.votes + (wanted ? 1 : -1), 0));

        var body = new FormData(form);
        body.set('want', wanted ? 'on' : 'off');
        fetch(form.action, {
            method: 'POST', body: body, credentials: 'same-origin',
            headers: {'Accept': 'application/json'}
        })
            .then(function (response) {
                return response.json().catch(function () { return {}; }).then(function (data) {
                    if (!response.ok) {
                        throw new Error(data.error || (response.status === 429
                            ? 'Zu viele Klicks, kurz warten.' : 'Stimme konnte nicht gespeichert werden.'));
                    }
                    return data;
                });
            })
            .then(function (data) {
                if (button.getAttribute('data-sequence') === String(sequence)) {
                    showVote(button, data.voted, data.votes);  // the server's count is the truth
                }
                refreshLiveNow();
            })
            .catch(function (error) {
                if (button.getAttribute('data-sequence') === String(sequence)) {
                    showVote(button, before.voted, before.votes);
                }
                showToast(error.message && error.message !== 'Failed to fetch' && error.message.indexOf('NetworkError') === -1
                    ? error.message : 'Keine Verbindung, Stimme nicht gespeichert.', {error: true});
            });
    });

    function showVote(button, voted, votes) {
        button.classList.toggle('voted', voted);
        button.setAttribute('aria-pressed', voted ? 'true' : 'false');
        button.title = voted ? 'Stimme zurücknehmen' : 'Dafür stimmen';
        button.querySelector('.vote_number').textContent = votes;
    }

    // -----------------------------------------------------------------------
    // live refresh: when the song changes or wishes/queue change, reload the [data-live] parts.
    // A tiny version check runs every few seconds (LIVE_POLL_SECONDS); the page itself is only fetched
    // when something changed.
    // Search results and forms are never touched.
    // -----------------------------------------------------------------------
    var DEFAULT_INTERVAL = 4000;

    function startLiveRefresh(root) {
        var version = root.getAttribute('data-live-version');
        var checkUrl = root.getAttribute('data-live-check');
        var pageUrl = root.getAttribute('data-live-page');
        var interval = parseInt(root.getAttribute('data-live-interval'), 10) || DEFAULT_INTERVAL;
        var timer = null;
        var busy = false;
        var stopped = false;
        var backoff = 1;

        function schedule() {
            clearTimeout(timer);
            if (!stopped) {
                timer = setTimeout(check, interval * backoff);
            }
        }

        function stop(message) {
            // party deleted or key regenerated: keep polling would count as guessing keys
            // against the IP everyone at the venue shares
            stopped = true;
            var notice = document.createElement('div');
            notice.className = 'flash flash_error';
            notice.textContent = message;
            root.prepend(notice);
        }

        function replaceLiveParts(html) {
            var fresh = new DOMParser().parseFromString(html, 'text/html');
            document.querySelectorAll('[data-live][id]').forEach(function (part) {
                var replacement = fresh.getElementById(part.id);
                if (replacement) {
                    part.replaceWith(document.importNode(replacement, true));
                }
            });
            // search form and results stay as they are, but disappear while wishes are paused
            var paused = document.querySelector('[data-paused]') !== null;
            document.querySelectorAll('[data-hide-when-paused]').forEach(function (element) {
                element.hidden = paused;
            });
            var freshRoot = fresh.querySelector('[data-live-version]');
            return freshRoot ? freshRoot.getAttribute('data-live-version') : null;
        }

        function check() {
            // background tabs don't poll: saves requests when everyone shares one IP at a party
            if (document.hidden || busy) {
                return schedule();
            }
            if (stopped) {
                return;
            }
            busy = true;
            fetch(checkUrl, {credentials: 'same-origin', cache: 'no-store'})
                .then(function (response) {
                    if (response.status === 404) {
                        stop('Diese Party gibt es nicht mehr (Schlüssel geändert oder gelöscht).');
                        return null;
                    }
                    backoff = response.status === 429 ? Math.min(backoff * 2, 15) : 1;
                    return response.ok ? response.json() : null;
                })
                .then(function (data) {
                    if (!data || data.v === version) {
                        return null;
                    }
                    return fetch(pageUrl, {credentials: 'same-origin', cache: 'no-store'})
                        .then(function (response) {
                            // e.g. redirected because the party was deleted: leave the page as it is
                            return response.ok && !response.redirected ? response.text() : null;
                        })
                        .then(function (html) {
                            if (html) {
                                version = replaceLiveParts(html) || data.v;
                            }
                        });
                })
                .catch(function () { /* network hiccup, try again next round */ })
                .finally(function () {
                    busy = false;
                    schedule();
                });
        }

        // stale-while-revalidate: the page shows what it has right away; coming back to the tab or
        // window, or getting the network back, checks right away instead of waiting for the next round
        function checkNow() {
            if (!document.hidden && !busy && !stopped) {
                clearTimeout(timer);
                backoff = 1;
                check();
            }
        }
        document.addEventListener('visibilitychange', checkNow);
        document.addEventListener('live:check-now', checkNow);
        window.addEventListener('focus', checkNow);
        window.addEventListener('online', checkNow);
        schedule();
    }

    document.addEventListener('DOMContentLoaded', function () {
        // undo toast rendered by the server after delete/reject: disappears after 8 seconds
        var undoToast = document.querySelector('[data-undo-toast]');
        if (undoToast) {
            setTimeout(function () { undoToast.remove(); }, 8000);
        }
        var root = document.querySelector('[data-live-version]');
        if (root) {
            startLiveRefresh(root);
        }
    });
})();
