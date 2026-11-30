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

    function poll(url) {
        fetch(url, {credentials: 'same-origin', cache: 'no-store'})
            .then(function (response) { return response.ok ? response.json() : null; })
            .then(function (state) { if (state) { render(state); } })
            .catch(function () { /* network hiccup, try again next round */ })
            .finally(function () { setTimeout(function () { poll(url); }, pollInterval); });
    }

    document.addEventListener('DOMContentLoaded', function () {
        var layout = document.querySelector('[data-state-url]');
        var page = document.querySelector('[data-live-interval]');
        pollInterval = (page && parseInt(page.getAttribute('data-live-interval'), 10)) || pollInterval;
        if (layout) {
            setTimeout(function () { poll(layout.getAttribute('data-state-url')); }, pollInterval);
        }
    });
})();
