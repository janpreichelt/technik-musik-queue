// Beamer screen: polls the party state and updates the page. Only textContent is used, never innerHTML.
(function () {
    var pollInterval = 4000;

    function fillList(list, tracks, withVotes) {
        list.replaceChildren();
        tracks.forEach(function (track) {
            var item = document.createElement('li');
            if (withVotes) {
                // votes first, so long titles can't push them out of view
                var votes = document.createElement('em');
                votes.className = 'screen_votes';
                votes.textContent = '▲ ' + track.votes;
                item.append(votes);
            }
            var cover;
            if (track.coverart) {
                cover = document.createElement('img');
                cover.src = track.coverart;
                cover.alt = '';
            } else {
                cover = document.createElement('span');
            }
            cover.className = 'screen_thumb';
            var text = document.createElement('span');
            text.className = 'screen_track';
            var name = document.createElement('strong');
            name.textContent = track.name;
            var artist = document.createElement('span');
            artist.textContent = ' ' + track.artist;
            text.append(name, artist);
            if (!withVotes && track.wished) {
                var badge = document.createElement('em');
                badge.textContent = ' Wunsch';
                text.append(badge);
            }
            item.append(cover, text);
            list.append(item);
        });
    }

    function render(state) {
        var current = state.current;
        var cover = document.getElementById('now-cover');
        document.getElementById('now-name').textContent = current ? current.name : 'Gerade läuft kein Song';
        document.getElementById('now-artist').textContent = current ? current.artist : '';
        var eq = document.querySelector('.screen_now .eq');
        if (eq) { eq.hidden = !current; }
        if (current && current.coverart) {
            if (cover.getAttribute('src') !== current.coverart) {
                cover.src = current.coverart;
            }
            cover.hidden = false;
        } else {
            cover.hidden = true;
        }
        document.getElementById('paused').hidden = state.active;
        fillList(document.getElementById('queue'), state.queue, false);
        fillList(document.getElementById('wishes'), state.wishes, true);
        document.getElementById('wishes-block').hidden = state.wishes.length === 0;
    }

    var pollTimer = null;
    var polling = false;
    var pollStopped = false;

    function poll(url, delay) {
        var next = pollInterval;
        clearTimeout(pollTimer);
        polling = true;
        fetch(url, {credentials: 'same-origin', cache: 'no-store'})
            .then(function (response) {
                if (response.status === 404) {
                    // party deleted or key regenerated: stop, otherwise every request counts
                    // as a guessed key against the IP of the whole venue
                    next = null;
                    document.getElementById('now-name').textContent = 'Party nicht gefunden';
                    document.getElementById('now-artist').textContent =
                        'Schlüssel geändert oder Party gelöscht. Bitte die Beamer-Ansicht neu öffnen.';
                    document.getElementById('now-cover').hidden = true;
                    return null;
                }
                if (response.status === 429) {
                    next = Math.min((delay || pollInterval) * 2, 60000); // back off
                    return null;
                }
                return response.ok ? response.json() : null;
            })
            .then(function (state) { if (state) { render(state); } })
            .catch(function () { /* network hiccup, try again next round */ })
            .finally(function () {
                polling = false;
                if (next === null) {
                    pollStopped = true;
                } else {
                    pollTimer = setTimeout(function () { poll(url, next); }, next);
                }
            });
    }

    document.addEventListener('DOMContentLoaded', function () {
        var layout = document.querySelector('[data-state-url]');
        var page = document.querySelector('[data-live-interval]');
        pollInterval = (page && parseInt(page.getAttribute('data-live-interval'), 10)) || pollInterval;
        if (layout) {
            var url = layout.getAttribute('data-state-url');
            pollTimer = setTimeout(function () { poll(url); }, pollInterval);
            // network back (venue Wi-Fi) or the beamer window shown again: update right away
            var pollNow = function () {
                if (!polling && !pollStopped && !document.hidden) { poll(url); }
            };
            window.addEventListener('online', pollNow);
            document.addEventListener('visibilitychange', pollNow);
        }
    });
})();
