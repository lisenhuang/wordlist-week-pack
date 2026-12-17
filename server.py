"""Serve WordList Week Pack and generate spelling lists with the Codex CLI."""

import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

LEVELS = ("Year 1-2", "Year 3-4", "Year 5-6", "Year 7-8")
STATIC_TYPES = {
    ".html", ".css", ".js", ".mjs", ".txt", ".svg", ".ico", ".png", ".jpg",
    ".jpeg", ".webp", ".gif", ".avif", ".woff", ".woff2", ".ttf", ".webmanifest",
}
CACHE_TTL = 6 * 3600
RATE_WINDOW = 3600
RATE_LIMIT = 20
lock = threading.Lock()
requests = OrderedDict()
cache = {}
pending = {}


def validate_request(data):
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")
    level, theme, count = (data.get(key) for key in ("level", "theme", "count"))
    if not isinstance(level, str) or level.replace("–", "-") not in LEVELS:
        raise ValueError("Invalid year level.")
    if (not isinstance(theme, str) or not 1 <= len(theme) <= 40 or not theme.strip()
            or not all(c.isalpha() or c == " " for c in theme)):
        raise ValueError("Theme must be 1–40 letters and spaces.")
    if type(count) is not int or not 4 <= count <= 16:
        raise ValueError("Count must be an integer from 4 to 16.")
    return level.replace("–", "-"), " ".join(theme.split()), count


def parse_words(output, count):
    # Skip CLI chatter and keep the last complete JSON array, including multiline output.
    decoder = json.JSONDecoder()
    items = []
    pos = 0
    while (start := output.find("[", pos)) != -1:
        try:
            items, pos = decoder.raw_decode(output, start)
        except json.JSONDecodeError:
            pos = start + 1

    unique = {}
    for word in items:
        if not isinstance(word, str) or not 2 <= len(word) <= 20:
            continue
        if re.fullmatch(r"[A-Za-z]+(?:['’-][A-Za-z]+)*", word):
            unique.setdefault(word.casefold().replace("’", "'"), word)
    if len(unique) != count:
        raise ValueError("Incomplete or invalid word list.")
    return list(unique.values())


def generate_words(level, theme, count):
    prompt = (
        f"Return ONLY a JSON array of exactly {count} unique single English spelling "
        f"words suitable for {level} pupils in New Zealand. Theme: \"{theme}\". "
        "Use NZ spelling, no proper nouns, no phrases, no commentary or markdown. "
        "Use 2–20 characters per word, only A-Z letters and internal hyphens or "
        f"apostrophes. Vary your selection using seed {secrets.token_hex(4)}."
    )
    result = subprocess.run(
        ["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only",
         "-c", 'approval_policy="never"', prompt],
        cwd="/tmp", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, encoding="utf-8", timeout=90, check=True,
    )
    return parse_words(result.stdout, count)


def get_words(level, theme, count, fresh):
    key = (level, theme.casefold(), count)
    with lock:
        now = time.monotonic()
        if not fresh and key in cache and cache[key][0] > now:
            return cache[key][1]
        # Share simultaneous requests for the same list and bound CLI processes.
        leader = key not in pending
        if leader:
            if len(pending) >= 4:
                raise RuntimeError("Generator busy.")
            pending[key] = Future()
        job = pending[key]
    if not leader:
        return job.result(timeout=95)

    try:
        words = generate_words(level, theme, count)
        with lock:
            if len(cache) >= 1024 and key not in cache:
                del cache[next(iter(cache))]
            cache[key] = (time.monotonic() + CACHE_TTL, words)
        job.set_result(words)
        return words
    except Exception as exc:
        job.set_exception(exc)
        raise
    finally:
        with lock:
            del pending[key]


def allow_request(ip):
    with lock:
        now = time.monotonic()
        cutoff = now - RATE_WINDOW
        # Entries are ordered by last request, so expired clients leave first.
        while requests and next(iter(requests.values()))[-1] <= cutoff:
            requests.popitem(last=False)
        hits = requests.setdefault(ip, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= RATE_LIMIT:
            return False
        hits.append(now)
        requests.move_to_end(ip)
        return True


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        # The default implementation includes untrusted URLs and query strings.
        pass

    def log_request(self, code="-", size="-"):
        method = self.command if self.command in ("GET", "HEAD", "POST") else "OTHER"
        print(f"{method} {code}", flush=True)

    def send_json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path == "/api/health":
            return self.send_json(200, {"ok": True})
        if path == "/":
            path = "/index.html"

        # Only publish web assets. Reject dotfiles, traversal and symlinks.
        try:
            file = Path.cwd()
            for part in path.removeprefix("/").split("/"):
                if not part or part.startswith(".") or "\\" in part or "\0" in part:
                    return self.send_error(404)
                file /= part
                if file.is_symlink():
                    return self.send_error(404)
            if file.suffix.lower() not in STATIC_TYPES or not file.is_file():
                return self.send_error(404)
            stream = file.open("rb")
        except OSError:
            return self.send_error(404)
        with stream:
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(file)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(stream.fileno()).st_size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(stream, self.wfile)

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path != "/api/words":
            return self.send_json(404, {"error": "Unknown endpoint."})

        first_hop = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        try:
            client = str(ip_address(first_hop))
        except ValueError:
            client = self.client_address[0]
        if not allow_request(client):
            return self.send_json(429, {"error": "Limit of 20 requests per hour.", "fallback": True})

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 4096 or self.headers.get_content_type() != "application/json":
                raise ValueError
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, RecursionError, TimeoutError):
            return self.send_json(400, {"error": "Expected a small JSON request.", "fallback": True})
        try:
            level, theme, count = validate_request(data)
        except ValueError as exc:
            return self.send_json(400, {"error": str(exc), "fallback": True})

        try:
            fresh = "fresh" in parse_qs(url.query, keep_blank_values=True)
            words = get_words(level, theme, count, fresh)
        except Exception as exc:
            # Subprocess exceptions may include the prompt. Log only their type.
            print(f"Generation failed ({type(exc).__name__})", flush=True)
            return self.send_json(502, {"error": "AI unavailable.", "fallback": True})
        self.send_json(200, {"words": words})


if __name__ == "__main__":
    address = ("127.0.0.1", int(os.environ.get("PORT", "18891")))
    with ThreadingHTTPServer(address, Handler) as server:
        print(f"Serving on http://{address[0]}:{address[1]}", flush=True)
        server.serve_forever()
