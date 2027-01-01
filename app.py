import json
import os
import random
import re
import threading
import urllib.parse
import urllib.request
from flask import Flask, Response, request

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

ICY_METAINT = 16384  # Standard interval in bytes between metadata blocks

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


def build_icy_metadata(title: str) -> bytes:
    """Formats the StreamTitle metadata block padded to a multiple of 16 bytes."""
    clean_title = title.replace("'", "").strip()
    meta_str = f"StreamTitle='{clean_title}';".encode("utf-8", errors="ignore")
    # ICY metadata length byte is in 16-byte chunks (max 255 * 16 = 4080 bytes)
    if len(meta_str) > 4080:
        meta_str = meta_str[:4080]
    padded_len = ((len(meta_str) + 15) // 16) * 16
    length_byte = bytes([padded_len // 16])
    return length_byte + meta_str.ljust(padded_len, b"\x00")


def audio_stream_generator(send_metadata: bool):
    """Continuously streams MP3 audio bytes with optional ICY metadata injected."""
    buffer = bytearray()

    while True:
        with LOCK:
            if not PLAYLIST:
                break
            track = random.choice(PLAYLIST)
            CURRENT_TRACK["title"] = track["title"]
            CURRENT_TRACK["date"] = track["date"]

        now_playing = f"{track['title']} ({track['date']})"
        meta_block = build_icy_metadata(now_playing)
        meta_sent_for_track = False

        try:
            req = urllib.request.Request(track["url"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                while True:
                    chunk = resp.read(ICY_METAINT if send_metadata else 32768)
                    if not chunk:
                        break

                    if not send_metadata:
                        yield chunk
                        continue

                    buffer.extend(chunk)
                    while len(buffer) >= ICY_METAINT:
                        yield bytes(buffer[:ICY_METAINT])
                        del buffer[:ICY_METAINT]
                        # Send the full title on the first block of each track, then empty blocks (b"\x00")
                        if not meta_sent_for_track:
                            yield meta_block
                            meta_sent_for_track = True
                        else:
                            yield b"\x00"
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
    wants_meta = request.headers.get("Icy-MetaData", "0") == "1"
    headers = {
        "Content-Type": "audio/mpeg",
        "Cache-Control": "no-cache, no-store",
        "Connection": "keep-alive",
        "icy-name": "Phil Hendrie Radio (90s - Sep 10 2021)",
        "icy-genre": "Comedy / Talk Radio",
    }
    if wants_meta:
        headers["icy-metaint"] = str(ICY_METAINT)

    return Response(
        audio_stream_generator(send_metadata=wants_meta),
        headers=headers,
        mimetype="audio/mpeg",
    )


threading.Thread(target=load_playlist, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
