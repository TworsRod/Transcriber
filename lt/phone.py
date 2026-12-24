"""Use a phone as a wireless microphone over your own Wi-Fi.

The phone opens a page served by this computer (HTTPS, because phone browsers only allow the microphone on secure
pages) and streams its audio here. Nothing goes through the internet. Pairing is a one-time secret in the link,
only one phone can claim it, and only devices on your local network are let in."""
import datetime
import ipaddress
import json
import os
import secrets
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import numpy as np

from . import config

WEB = config.APP_DIR / "web"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'")
IDLE_STOP = 45 * 60  # sharing switches itself off after this long with no contact from the phone


def lan_ips():
    """This computer's address(es) on the local network."""
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no packet is sent; this just asks the OS which network card would be used
        found.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return [ip for ip in found if ip and not ip.startswith("127.")]


def make_cert(ips, folder):
    """A fresh self-signed certificate for this network address. The phone will ask you to trust it once."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Live Transcriber (this computer)")])
    now = datetime.datetime.now(datetime.timezone.utc)
    sans = [x509.IPAddress(ipaddress.ip_address(i)) for i in ips] + [x509.DNSName("localhost")]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    kp, cp = folder / "key.pem", folder / "cert.pem"
    fd = os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # private from the first moment it exists
    with os.fdopen(fd, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cp, kp


def _same(a, b):
    """Compare two secrets. As bytes, so odd characters in what a stranger sends can't crash the check."""
    return secrets.compare_digest(str(a).encode("utf-8", "replace"), str(b).encode("utf-8", "replace"))


class PhoneSource:
    """Looks like a microphone to the recording engine, but the sound arrives from the phone."""
    def __init__(self):
        self.buf = np.zeros(0, dtype=np.float32)
        self.cv = threading.Condition()
        self.closed = False
        self.last_audio = 0.0

    def feed(self, pcm_bytes):
        pcm = np.frombuffer(pcm_bytes[: len(pcm_bytes) // 2 * 2], dtype="<i2").astype(np.float32) / 32768
        with self.cv:
            self.buf = np.concatenate([self.buf, pcm])[-16000 * 120:]  # never hold more than 2 minutes
            self.last_audio = time.time()
            self.cv.notify_all()

    def recorder(self, samplerate=16000, channels=1, blocksize=None):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def record(self, numframes):
        end = time.time() + 0.5
        with self.cv:
            while len(self.buf) < numframes and not self.closed and time.time() < end:
                self.cv.wait(0.05)
            if len(self.buf) >= numframes:
                out, self.buf = self.buf[:numframes], self.buf[numframes:]
                return out.reshape(-1, 1)
        return np.zeros((numframes, 1), dtype=np.float32)  # the phone went quiet: keep time with silence


class PhoneHub:
    """Owns the phone server. `app` supplies: phone_start(source), phone_stop(), phone_view() -> dict."""
    def __init__(self, app):
        self.app = app
        self.httpd = None
        self.token = ""
        self.claim = ""
        self.source = None
        self.url = ""
        self.last_seen = 0.0
        self.connected = False

    @property
    def running(self):
        return self.httpd is not None

    def start(self):
        if self.running:
            return self.url
        from . import extras
        extras.need("phone")
        ips = lan_ips()
        if not ips:
            raise RuntimeError("This computer doesn't seem to be on Wi-Fi or a network. Connect it, then try again.")
        cert, key = make_cert(ips, config.DATA_DIR / "phone")
        self.token = secrets.token_urlsafe(18)
        self.claim, self.source, self.connected = "", PhoneSource(), False
        hub = self
        handler = type("PhoneHandler", (_Handler,), {"hub": hub})
        httpd = _Server(("0.0.0.0", 0), handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(cert), str(key))
        for f in (cert, key):  # loaded now, so the private key doesn't need to stay on disk (or be copied into a backup)
            try:
                f.unlink()
            except OSError:
                pass
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)  # handshake happens per connection, off the accept loop
        httpd.daemon_threads = True
        self.httpd = httpd
        self.last_seen = time.time()
        self.url = f"https://{ips[0]}:{httpd.server_address[1]}/p/{self.token}"
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        threading.Thread(target=self._idle_watch, daemon=True).start()
        return self.url

    def _idle_watch(self):
        httpd = self.httpd
        while self.httpd is httpd and httpd is not None:
            time.sleep(30)
            if self.httpd is httpd and time.time() - self.last_seen > IDLE_STOP and not self.app.recording:
                self.stop()

    def stop(self):
        httpd, self.httpd = self.httpd, None
        if self.source:
            self.source.closed = True
        self.token = ""  # the link stops working at once
        if httpd:
            threading.Thread(target=lambda: (httpd.shutdown(), httpd.server_close()), daemon=True).start()
        for f in ("key.pem", "cert.pem"):  # the certificate's private key isn't kept around
            try:
                (config.DATA_DIR / "phone" / f).unlink()
            except OSError:
                pass

    def status(self):
        return {"running": self.running, "url": self.url if self.running else "", "connected": self.connected and self.running}


class _Server(ThreadingHTTPServer):
    MAX_CONNECTIONS = 24  # one phone needs two or three; anyone else on the Wi-Fi can't pin down hundreds of threads

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._slots = threading.BoundedSemaphore(self.MAX_CONNECTIONS)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)  # too many at once: turn the extra ones away
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        pass  # failed handshakes and dropped connections from the network are not worth a message


class _Handler(BaseHTTPRequestHandler):
    hub = None
    timeout = 60

    def setup(self):
        self.request.settimeout(5)
        self.request.do_handshake()
        self.request.settimeout(60)
        super().setup()

    protocol_version = "HTTP/1.1"
    server_version = "LiveTranscriber"

    def log_message(self, *a):
        pass

    def _send(self, status, body=b"", ctype="application/json", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj).encode())

    def _cookie(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "ph":
                return v
        return ""

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def _body(self, limit):
        try:
            n = max(0, int(self.headers.get("Content-Length") or 0))
        except ValueError:
            n = limit + 1
        if n > limit:
            self.close_connection = True
            return None
        return self.rfile.read(n) if n else b""

    def _handle(self):
        hub = self.hub
        try:
            ip = ipaddress.ip_address(self.client_address[0].split("%")[0])
            if not (ip.is_private or ip.is_loopback or ip.is_link_local):
                return self._send(403, b"Forbidden", "text/plain")
            parts = [p for p in urlparse(self.path).path.split("/") if p]
            if len(parts) < 2 or parts[0] != "p" or not hub.token or not _same(parts[1], hub.token):
                return self._send(404, b"Not found", "text/plain")
            hub.last_seen = time.time()
            rest = parts[2:]
            mine = self._cookie()
            if rest == [] and self.command == "GET":
                if hub.claim and not (mine and _same(mine, hub.claim)):
                    return self._send(403, "Another phone is already connected. Stop phone sharing on the computer and start it again.".encode(), "text/plain")
                if not hub.claim:
                    hub.claim = secrets.token_urlsafe(18)
                    hub.connected = True
                    hub.app.hub.publish("phone", connected=True)
                    mine = hub.claim
                html = (WEB / "phone.html").read_bytes().replace(b'src="phone.js"', f'src="/p/{hub.token}/phone.js"'.encode())
                return self._send(200, html, "text/html; charset=utf-8",
                                  {"Set-Cookie": f"ph={hub.claim}; Path=/; Secure; HttpOnly; SameSite=Strict"})
            if rest == ["phone.js"] and self.command == "GET":
                return self._send(200, (WEB / "phone.js").read_bytes(), "application/javascript; charset=utf-8")
            if not (mine and hub.claim and _same(mine, hub.claim)):
                return self._send(403, b"Forbidden", "text/plain")
            if rest == ["state"] and self.command == "GET":
                return self._json(hub.app.phone_view())
            if rest == ["record"] and self.command == "POST":
                body = self._body(2000)
                if body is None:
                    return self._json({"error": "Too much data."}, 413)
                action = (json.loads(body or b"{}") or {}).get("action")
                try:
                    if action == "start":
                        hub.app.phone_start(hub.source)
                    elif action == "stop":
                        hub.app.phone_stop()
                    else:
                        return self._json({"error": "Unknown action."}, 400)
                except Exception as e:
                    return self._json({"error": str(e)}, 409)
                return self._json({"ok": True})
            if rest == ["audio"] and self.command == "POST":
                body = self._body(1 << 20)
                if body is None:
                    return self._json({"error": "Too much data."}, 413)
                hub.source.feed(body)
                return self._json({"ok": True})
            return self._send(404, b"Not found", "text/plain")
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            pass
        except Exception:
            try:
                self._json({"error": "Something went wrong."}, 500)
            except OSError:
                pass
