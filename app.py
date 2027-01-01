import json
import os
import random
import re
import threading
import urllib.parse
import urllib.request
from flask import Flask, jsonify, render_template_string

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
# Matches YYYY-MM-DD or YYYY_MM_DD from 1990 through 2021
DATE_REGEX = re.compile(r"(199\d|20[0-1]\d|202[0-1])[-_](0[1-9]|1[0-2])[-_](0[1-9]|[12]\d|3[01])")

PLAYLIST = []
LOCK = threading.Lock()
STATUS = "Initializing archive scan..."


def load_playlist():
    global PLAYLIST, STATUS
    tracks = []
    for idx, item_id in enumerate(COLLECTIONS, start=1):
        STATUS = f"Scanning {item_id} ({idx}/{len(COLLECTIONS)})..."
        url = f"https://archive.org/metadata/{item_id}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print(f"Skipping {item_id}: {e}")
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
                stream_url = f"https://archive.org/download/{item_id}/{urllib.parse.quote(name)}"
                title = f.get("title") or name.rsplit(".", 1)[0]
                tracks.append({
                    "title": title,
                    "date": ep_date,
                    "url": stream_url,
                })

    random.shuffle(tracks)
    with LOCK:
        PLAYLIST = tracks
        STATUS = f"Ready ({len(tracks)} episodes through {CUTOFF_DATE})"
    print(STATUS)


HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Phil Hendrie Radio (1990s – Sep 10, 2021)</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: #000000;
      color: #ff2a2a;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, monospace;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      padding: 20px;
      text-align: center;
    }
    .card {
      border: 1px solid #ff2a2a;
      border-radius: 12px;
      padding: 24px;
      width: 100%;
      max-width: 440px;
      background: #0a0000;
    }
    h1 { font-size: 1.35rem; margin-bottom: 6px; letter-spacing: 0.5px; }
    .sub { font-size: 0.85rem; color: #cc2222; margin-bottom: 20px; }
    #now-title { font-size: 1rem; font-weight: 600; margin-bottom: 6px; min-height: 2.6em; }
    #now-date { font-size: 0.8rem; color: #aa1e1e; margin-bottom: 18px; }
    audio { width: 100%; margin-bottom: 18px; filter: invert(1) hue-rotate(180deg); }
    .controls { display: flex; gap: 10px; justify-content: center; }
    button {
      background: #000;
      color: #ff2a2a;
      border: 1px solid #ff2a2a;
      border-radius: 8px;
      padding: 10px 18px;
      font-size: 0.9rem;
      cursor: pointer;
    }
    button:active { background: #330000; }
    #status { margin-top: 16px; font-size: 0.78rem; color: #991a1a; }
  </style>
</head>
<body>
  <div class="card">
    <h1>PHIL HENDRIE RADIO</h1>
    <div class="sub">Early 90s – Sept 10, 2021</div>
    <div id="now-title">Loading playlist...</div>
    <div id="now-date"></div>
    <audio id="player" controls autoplay playsinline></audio>
    <div class="controls">
      <button onclick="prevTrack()">⏮ Prev</button>
      <button onclick="nextTrack()">⏭ Skip</button>
      <button onclick="shuffleAndPlay()">🔀 Shuffle</button>
    </div>
    <div id="status">Connecting...</div>
  </div>

  <script>
    let tracks = [];
    let index = 0;
    const player = document.getElementById("player");
    const titleEl = document.getElementById("now-title");
    const dateEl = document.getElementById("now-date");
    const statusEl = document.getElementById("status");

    async function fetchPlaylist() {
      const res = await fetch("/api/playlist");
      const data = await res.json();
      statusEl.textContent = data.status;
      if (data.tracks.length === 0) {
        setTimeout(fetchPlaylist, 3000);
        return;
      }
      tracks = data.tracks;
      index = 0;
      playCurrent();
    }

    function playCurrent() {
      if (!tracks.length) return;
      const t = tracks[index];
      titleEl.textContent = t.title;
      dateEl.textContent = "Air date: " + t.date;
      player.src = t.url;
      player.play().catch(() => {});
      if ("mediaSession" in navigator) {
        navigator.mediaSession.metadata = new MediaMetadata({
          title: t.title,
          artist: "The Phil Hendrie Show",
          album: t.date
        });
      }
    }

    function nextTrack() {
      if (!tracks.length) return;
      index = (index + 1) % tracks.length;
      playCurrent();
    }

    function prevTrack() {
      if (!tracks.length) return;
      index = (index - 1 + tracks.length) % tracks.length;
      playCurrent();
    }

    function shuffleAndPlay() {
      for (let i = tracks.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [tracks[i], tracks[j]] = [tracks[j], tracks[i]];
      }
      index = 0;
      playCurrent();
    }

    player.addEventListener("ended", nextTrack);
    player.addEventListener("error", () => setTimeout(nextTrack, 1500));
    fetchPlaylist();
  </script>
</body>
</html>
"""


@app.route("/")
def home():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/playlist")
def api_playlist():
    with LOCK:
        return jsonify({"status": STATUS, "tracks": PLAYLIST})


# Kick off background scan immediately when Gunicorn imports app
threading.Thread(target=load_playlist, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
