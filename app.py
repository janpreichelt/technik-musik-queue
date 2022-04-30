from flask import Flask, render_template, request
import spotipy
from spotipy.oauth2 import SpotifyOAuth

scopes = ["user-library-read", "app-remote-control", "user-read-currently-playing", "streaming",
          "user-modify-playback-state", "user-read-playback-position", "user-read-playback-state"]

sp = spotipy.Spotify(auth_manager=SpotifyOAuth(scope=scopes))

app = Flask(__name__)


@app.route('/', methods=['GET', 'POST'])
def index():
    current = sp.currently_playing()

    if current is None:
        return "Service Offline"

    current_track = current['item']
    if 'search' in request.args.keys():
        formatted_results = list(map(get_formatted_track,
                                     sp.search(q=request.args['search'], limit=10)['tracks']['items']))
        return render_template('index.html',
                               current_track=get_formatted_track(current_track),
                               results=formatted_results,
                               search=request.args['search'])
    elif 'id' in request.form.keys():
        sp.add_to_queue(request.form['id'])
        return render_template('index.html', current_track=get_formatted_track(current_track), added=True)

    return render_template('index.html', current_track=get_formatted_track(current_track))


def get_formatted_track(track):
    return {
        'id': track['id'],
        'name': track['name'],
        'artist': track['artists'][0]['name'],
        'coverart': track['album']['images'][0]['url']
    }


if __name__ == '__main__':
    app.run()
