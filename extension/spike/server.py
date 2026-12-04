"""Spike control server: hands probe commands to the spike extension's content scripts and collects results.

Bound to 127.0.0.1:8021 only. Commands are a fixed vocabulary interpreted by content.js; nothing is evaluated.
"""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).parent
MEDIA = HERE / "media"
LOG = HERE / "results.jsonl"
lock = threading.Lock()
queue: list[dict] = []
results: dict[str, dict] = {}
clients: dict[str, dict] = {}
next_id = 0


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("content-length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/poll":
            href, frame, cid = q.get("href", ""), q.get("frame", "top"), q.get("cid", "")
            with lock:
                clients[cid] = {"cid": cid, "href": href, "frame": frame, "tab": q.get("tab"), "seen": time.time()}
                for c in queue:
                    if c.get("claimed"):
                        continue
                    if c.get("cid") and c["cid"] != cid:
                        continue
                    if c.get("target") and c["target"] not in href:
                        continue
                    if c.get("frame", "top") not in (frame, "any"):
                        continue
                    c["claimed"] = cid
                    return self._json(200, c)
            self.send_response(204)
            self.end_headers()
            return
        if u.path == "/clients":
            now = time.time()
            with lock:
                live = [c | {"age": round(now - c["seen"], 1)} for c in clients.values() if now - c["seen"] < 15]
            return self._json(200, live)
        if u.path == "/result":
            with lock:
                r = results.get(q.get("id", ""))
            return self._json(200, r) if r else self._json(404, {})
        if u.path.startswith("/media/"):
            f = MEDIA / Path(u.path[len("/media/") :]).name
            if not f.is_file():
                return self._json(404, {})
            data = f.read_bytes()
            ctype = {".png": "image/png", ".jpg": "image/jpeg", ".mp4": "video/mp4"}.get(f.suffix, "application/octet-stream")
            self.send_response(200)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._json(404, {})

    def do_POST(self):
        global next_id
        u = urlparse(self.path)
        if u.path == "/enqueue":
            cmd = self._body()
            with lock:
                next_id += 1
                cmd["id"] = str(next_id)
                queue.append(cmd)
            return self._json(200, {"id": cmd["id"]})
        if u.path == "/result":
            r = self._body()
            r["at"] = time.time()
            with lock:
                results[str(r.get("id"))] = r
                with LOG.open("a") as fh:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            return self._json(200, {"ok": True})
        if u.path == "/clear":
            with lock:
                queue.clear()
            return self._json(200, {"ok": True})
        self._json(404, {})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8021
    print(f"spike server on 127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
