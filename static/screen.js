// Beamer screen: polls the party state and updates the page. Only textContent is used, never innerHTML.
(function () {
    var POLL_INTERVAL = 5000;

    function fillList(list, tracks, withVotes) {
        list.replaceChildren();
        tracks.forEach(function (track) {
            var item = document.createElement('li');
            var name = document.createElement('strong');
            name.textContent = track.name;
            var artist = document.createElement('span');
            artist.textContent = ' ' + track.artist;
            if (withVotes) {
                // votes first, so long titles can't push them out of view
                var votes = document.createElement('em');
                votes.textContent = '▲ ' + track.votes + ' ';
                item.append(votes);
            }
            item.append(name, artist);
            if (!withVotes && track.wished) {
                var badge = document.createElement('em');
                badge.textContent = ' Wunsch';
                item.append(badge);
            }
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
            .finally(function () { setTimeout(function () { poll(url); }, POLL_INTERVAL); });
    }

    document.addEventListener('DOMContentLoaded', function () {
        var layout = document.querySelector('[data-state-url]');
        if (layout) {
            setTimeout(function () { poll(layout.getAttribute('data-state-url')); }, POLL_INTERVAL);
        }
    });
})();
