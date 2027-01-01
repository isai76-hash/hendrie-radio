import json
import os
import random
import re
import threading
import urllib.parse
import urllib.request
from flask import Flask, Response

app = Flask(__name__)

COLLECTIONS = [
    "phs-archive1of6",
    "phs-archive2of6",
    "phs-archive3of6",
    "phs-archive4of6",
    "phs-archive5of6",
    "phs-archive6of6",
]

CUTOFF_DATE = "2021-09-10"
DATE_REGEX = re.compile(r"(199\d|20[0-1]\d|202[0-1])[-_](0[1-9]|1[0-2])[-_](0[1-9]|[12]\d|3[01])")

PLAYLIST = []
LOCK = threading.Lock()
CURRENT_TRACK = {"title": "Loading archive...", "date": ""}


def load_playlist():
    global PLAYLIST
    tracks = []
    for item_id in COLLECTIONS:
        url = f"https://archive.org/metadata/{item_id}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue

        for f in data.get("files", []):
            name = f.get("name", "")
            if not name.lower().endswith(".mp3"):
                continue
            match = DATE_REGEX.search(name)
            if not match:
                continue
            ep_date = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
            if ep_date <= CUTOFF_DATE:
                tracks.append({
                    "title": f.get("title") or name.rsplit(".", 1)[0],
                    "date": ep_date,
                    "url": f"https://archive.org/download/{item_id}/{urllib.parse.quote(name)}",
                })

    random.shuffle(tracks)
    with LOCK:
        PLAYLIST = tracks


def audio_stream_generator():
    """Continuously streams MP3 audio bytes back-to-back like a live radio station."""
    while True:
        with LOCK:
            if not PLAYLIST:
                break
            track = random.choice(PLAYLIST)
            CURRENT_TRACK["title"] = track["title"]
            CURRENT_TRACK["date"] = track["date"]

        try:
            req = urllib.request.Request(track["url"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                while True:
                    chunk = resp.read(32768)
                    if not chunk:
                        break
                    yield chunk
        except Exception:
            continue


@app.route("/")
def status():
    return {
        "station": "Phil Hendrie Live Radio (1990s - Sep 10, 2021)",
        "stream_url": "https://hendrie-radio-production.up.railway.app/stream",
        "now_playing": CURRENT_TRACK,
        "episodes_loaded": len(PLAYLIST),
    }


@app.route("/stream")
def stream():
    headers = {
        "Content-Type": "audio/mpeg",
        "Cache-Control": "no-cache, no-store",
        "Connection": "keep-alive",
        "icy-name": "Phil Hendrie Radio (90s - Sep 10 2021)",
    }
    return Response(audio_stream_generator(), headers=headers, mimetype="audio/mpeg")


threading.Thread(target=load_playlist, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
