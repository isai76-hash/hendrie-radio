import collections
import json
import os
import random
import re
import threading
import time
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
DATE_REGEX = re.compile(
    r"(199\d|20[0-1]\d|202[0-1])[-_](0[1-9]|1[0-2])[-_](0[1-9]|[12]\d|3[01])"
)

ICY_METAINT = 16384
CHUNK_SIZE = 4096
PREBUFFER_BYTES = 131072  # ~128 KB rolling history so new listeners join mid-show
STREAM_PACE_SLEEP = 0.06  # Gentle pacing to avoid flooding buffers on reconnect

STATE_LOCK = threading.Lock()
PLAYLIST = []
QUEUE = []
CURRENT_TRACK = {"title": "Loading archive...", "date": "", "started_at": None}
RING_BUFFER = collections.deque()
RING_BUFFER_BYTES = 0
SUBSCRIBERS = set()
BROADCAST_SEQ = 0


def load_playlist():
    global PLAYLIST, QUEUE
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
                tracks.append(
                    {
                        "title": f.get("title") or name.rsplit(".", 1)[0],
                        "date": ep_date,
                        "url": f"https://archive.org/download/{item_id}/{urllib.parse.quote(name)}",
                    }
                )

    random.shuffle(tracks)
    with STATE_LOCK:
        PLAYLIST = tracks
        QUEUE = list(tracks)


def next_track():
    global QUEUE
    with STATE_LOCK:
        if not PLAYLIST:
            return None
        if not QUEUE:
            QUEUE = list(PLAYLIST)
            random.shuffle(QUEUE)
        return QUEUE.pop()


def publish_chunk(chunk: bytes):
    global RING_BUFFER_BYTES, BROADCAST_SEQ
    with STATE_LOCK:
        BROADCAST_SEQ += 1
        item = (BROADCAST_SEQ, chunk)
        RING_BUFFER.append(item)
        RING_BUFFER_BYTES += len(chunk)
        while RING_BUFFER_BYTES > PREBUFFER_BYTES and len(RING_BUFFER) > 1:
            _, dropped = RING_BUFFER.popleft()
            RING_BUFFER_BYTES -= len(dropped)

        dead = []
        for q in SUBSCRIBERS:
            try:
                if len(q) > 256:
                    q.popleft()
                q.append(item)
            except Exception:
                dead.append(q)
        for q in dead:
            SUBSCRIBERS.discard(q)


def build_icy_metadata(title: str) -> bytes:
    clean_title = title.replace("'", "").replace(";", "").strip()
    meta_bytes = f"StreamTitle='{clean_title}';".encode("utf-8", errors="ignore")
    if len(meta_bytes) > 4080:
        meta_bytes = meta_bytes[:4080]
    padded_len = ((len(meta_bytes) + 15) // 16) * 16
    length_byte = bytes([padded_len // 16])
    return length_byte + meta_bytes.ljust(padded_len, b"\x00")


def broadcast_loop():
    """Single 24/7 master broadcast feeding all connected listeners."""
    while True:
        track = next_track()
        if not track:
            time.sleep(3)
            continue

        label = f"Phil Hendrie - {track['title']} ({track['date']})"
        with STATE_LOCK:
            CURRENT_TRACK["title"] = track["title"]
            CURRENT_TRACK["date"] = track["date"]
            CURRENT_TRACK["started_at"] = int(time.time())

        try:
            req = urllib.request.Request(
                track["url"], headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                while True:
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    publish_chunk(chunk)
                    time.sleep(STREAM_PACE_SLEEP)
        except Exception:
            time.sleep(1)


def client_stream_generator(wants_icy: bool):
    sub_queue = collections.deque()
    last_seq = -1

    with STATE_LOCK:
        # Seed with recent rolling audio so playback starts without waiting for a new track
        for seq, buf in RING_BUFFER:
            sub_queue.append((seq, buf))
        SUBSCRIBERS.add(sub_queue)

    audio_acc = bytearray()
    blocks_since_meta = 0
    last_title_sent = None

    try:
        while True:
            item = None
            with STATE_LOCK:
                while sub_queue and sub_queue[0][0] <= last_seq:
                    sub_queue.popleft()
                if sub_queue:
                    item = sub_queue.popleft()

            if item is None:
                time.sleep(0.05)
                continue

            seq, chunk = item
            last_seq = seq

            if not wants_icy:
                yield chunk
                continue

            audio_acc.extend(chunk)
            while len(audio_acc) >= ICY_METAINT:
                yield bytes(audio_acc[:ICY_METAINT])
                del audio_acc[:ICY_METAINT]
                blocks_since_meta += 1

                with STATE_LOCK:
                    title = CURRENT_TRACK["title"]
                    ep_date = CURRENT_TRACK["date"]
                current_label = f"Phil Hendrie - {title} ({ep_date})".strip()

                # Send metadata on track change and periodically so late joiners see it
                if current_label != last_title_sent or blocks_since_meta % 6 == 0:
                    yield build_icy_metadata(current_label)
                    last_title_sent = current_label
                else:
                    yield b"\x00"
    finally:
        with STATE_LOCK:
            SUBSCRIBERS.discard(sub_queue)


@app.route("/")
def status():
    with STATE_LOCK:
        info = dict(CURRENT_TRACK)
        loaded = len(PLAYLIST)
        listeners = len(SUBSCRIBERS)
    return {
        "station": "Phil Hendrie Live Radio (1990s - Sep 10, 2021)",
        "stream_url": "https://hendrie-radio-production.up.railway.app/stream",
        "now_playing": info,
        "episodes_loaded": loaded,
        "active_listeners": listeners,
    }


@app.route("/stream")
def stream():
    icy_hdr = request.headers.get("Icy-MetaData", "").strip()
    wants_icy = icy_hdr == "1"
    headers = {
        "Content-Type": "audio/mpeg",
        "Cache-Control": "no-cache, no-store",
        "Connection": "keep-alive",
        "icy-name": "Phil Hendrie Radio (90s - Sep 10 2021)",
        "icy-genre": "Comedy / Talk Radio",
    }
    if wants_icy:
        headers["icy-metaint"] = str(ICY_METAINT)

    return Response(
        client_stream_generator(wants_icy=wants_icy),
        headers=headers,
        mimetype="audio/mpeg",
    )


threading.Thread(target=load_playlist, daemon=True).start()
threading.Thread(target=broadcast_loop, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
