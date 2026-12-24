"""A tiny stand-in for the Ollama server that misbehaves on purpose. The 'model' name in the request picks the behaviour."""
import json
import socket
import threading


def _chunk(b):
    return f"{len(b):x}\r\n".encode() + b + b"\r\n"


def _line(obj):
    return _chunk(json.dumps(obj).encode() + b"\n")


HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nTransfer-Encoding: chunked\r\n\r\n"


def _plain(code, reason, obj):
    b = json.dumps(obj).encode()
    return f"HTTP/1.1 {code} {reason}\r\nContent-Type: application/json\r\nContent-Length: {len(b)}\r\n\r\n".encode() + b


def _read_request(conn):
    conn.settimeout(5)
    buf = b""
    while b"\r\n\r\n" not in buf:
        c = conn.recv(65536)
        if not c:
            return None
        buf += c
    head, _, rest = buf.partition(b"\r\n\r\n")
    n = next((int(x.split(b":")[1]) for x in head.split(b"\r\n") if x.lower().startswith(b"content-length:")), 0)
    while len(rest) < n:
        rest += conn.recv(65536)
    try:
        return json.loads(rest or b"{}")
    except ValueError:
        return {}


class FakeOllama:
    """Modes (the request's model name): ok, midstream_error, first_error, truncated, hangup, garbage, thinking_only,
    http500, rejects_think (400 unless the request has no 'think' key)."""

    def __init__(self):
        self.seen = []
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.srv.settimeout(0.2)
        self.url = f"http://127.0.0.1:{self.srv.getsockname()[1]}"
        self.stop = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self.stop.is_set():
            try:
                c, _ = self.srv.accept()
            except OSError:
                continue
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, conn):
        try:
            req = _read_request(conn)
            if req is None:
                return
            self.seen.append(req)
            mode = req.get("model", "ok")
            if mode == "http500":
                conn.sendall(_plain(500, "Internal Server Error", {"error": "model requires more system memory (5.9 GiB) than is available (4.6 GiB)"}))
            elif mode == "rejects_think" and "think" in req:
                conn.sendall(_plain(400, "Bad Request", {"error": "json: unknown field \"think\""}))
            elif mode == "hangup":
                pass
            elif mode == "garbage":
                conn.sendall(HEAD + _chunk(b"<html>proxy says no</html>\n") + b"0\r\n\r\n")
            elif mode == "first_error":
                conn.sendall(HEAD + _line({"error": "an error was encountered while running the model"}) + b"0\r\n\r\n")
            elif mode == "midstream_error":
                conn.sendall(HEAD + b"".join(_line({"response": w, "done": False}) for w in ("## Summary\n", "The lecture ", "covered "))
                             + _line({"error": "an error was encountered while running the model: unexpected EOF"}) + b"0\r\n\r\n")
            elif mode == "truncated":
                conn.sendall(HEAD + _line({"response": "partial ", "done": False}))  # then the connection just ends
            elif mode == "thinking_only":
                conn.sendall(HEAD + b"".join(_line({"thinking": "hmm", "response": "", "done": False}) for _ in range(5))
                             + _line({"response": "", "done": True, "done_reason": "length"}) + b"0\r\n\r\n")
            else:
                conn.sendall(HEAD + _line({"response": "Good ", "done": False}) + _line({"response": "notes.", "done": False})
                             + _line({"response": "", "done": True, "done_reason": "stop"}) + b"0\r\n\r\n")
        except OSError:
            pass
        finally:
            conn.close()

    def close(self):
        self.stop.set()
        self.srv.close()
