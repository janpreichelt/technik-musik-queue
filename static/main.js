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
        if (event.defaultPrevented || (event.target.method || '').toLowerCase() !== 'post') {
            return;
        }
        event.target.querySelectorAll('button[type="submit"]').forEach(function (button) {
            setTimeout(function () { button.disabled = true; }, 0);
        });
    });

    // buttons disabled by the double submit protection stay disabled when going back in the browser
    window.addEventListener('pageshow', function () {
        document.querySelectorAll('button[disabled]').forEach(function (button) { button.disabled = false; });
    });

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

        // coming back to the tab: check right away instead of waiting
        document.addEventListener('visibilitychange', function () {
            if (!document.hidden) {
                clearTimeout(timer);
                check();
            }
        });
        schedule();
    }

    document.addEventListener('DOMContentLoaded', function () {
        var root = document.querySelector('[data-live-version]');
        if (root) {
            startLiveRefresh(root);
        }
    });
})();
