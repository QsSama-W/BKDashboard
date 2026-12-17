"""HTTP server: routing, request/response helpers, static files, WebSocket."""

import base64
import gzip
import hashlib
import json
import mimetypes
import os
import re
import socket
import struct
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__, auth, conf, db, firewall

ROUTES = []
STATIC_CACHE = {}
STATIC_LOCK = threading.Lock()
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_JSON = 2 * 1024 * 1024

CTYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}


class Resp:
    def __init__(self, body=b"", status=200, ctype="application/json; charset=utf-8", headers=None):
        self.body = body
        self.status = status
        self.ctype = ctype
        self.headers = headers or {}


class StreamResp:
    """Serve a file from disk without loading it into memory."""

    def __init__(self, path, filename=None, ctype="application/octet-stream"):
        self.path = path
        self.filename = filename or os.path.basename(path)
        self.ctype = ctype
        self.status = 200
        self.headers = {}


WS_HANDLED = object()


def ok(data=None, **kw):
    payload = {"ok": True}
    if data is not None:
        payload["data"] = data
    payload.update(kw)
    return Resp(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))


def err(message, status=400, **kw):
    payload = {"ok": False, "error": str(message)}
    payload.update(kw)
    return Resp(json.dumps(payload, ensure_ascii=False).encode("utf-8"), status=status)


def text(s, status=200):
    return Resp(s.encode("utf-8") if isinstance(s, str) else s, status=status,
                ctype="text/plain; charset=utf-8")


def route(method, pattern, auth_required=True, need_header=True):
    def deco(fn):
        ROUTES.append({
            "method": method.upper(),
            "re": re.compile("^" + pattern + "$"),
            "fn": fn,
            "auth": auth_required,
            "hdr": need_header,
        })
        return fn
    return deco


def write_error_log(msg):
    try:
        os.makedirs(conf.LOG_DIR, exist_ok=True)
        with open(os.path.join(conf.LOG_DIR, "error.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


class Ctx:
    def __init__(self, handler, params):
        self.h = handler
        self.params = params
        self.method = handler.command
        u = urlparse(handler.path)
        self.path = unquote(u.path)
        self.query = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.ip = handler.client_ip()
        self.ua = handler.headers.get("User-Agent", "")[:200]
        self.session = getattr(handler, "session", None)
        self._body = None
        self.clen = handler.body_len
        self.read_n = 0
        self.body_done = self.clen <= 0

    @property
    def user(self):
        return (self.session or {}).get("user_id", 0)

    def json(self):
        if self._body is None:
            left = max(0, self.clen - self.read_n)
            if left > MAX_JSON:
                # too big to buffer: leave the bytes in the socket and drop the
                # connection afterwards, otherwise keep-alive parses garbage.
                self.mark_body_done()
                self.h.close_connection = True
                self._body = {}
            else:
                raw = self.h.rfile.read(left) if left else b""
                self.read_n += len(raw)
                self.body_done = self.read_n >= self.clen
                self.h.body_read = self.read_n
                try:
                    self._body = json.loads(raw or b"{}")
                except Exception:
                    self._body = {}
        return self._body or {}

    def mark_body_done(self):
        """Call after reading the body yourself (streaming uploads)."""
        self.read_n = self.clen
        self.body_done = True
        self.h.body_read = self.read_n

    def drain(self):
        """Discard any unread request body so keep-alive stays in sync.

        Handlers that never touch the body would otherwise leave bytes in the
        socket and the next request on the same connection gets parsed as
        garbage (the classic '501 Unsupported method' symptom).
        """
        if self.body_done:
            return
        left = max(0, self.clen - self.read_n)
        left = min(left, 8 * 1024 * 1024)
        try:
            while left > 0:
                chunk = self.h.rfile.read(min(65536, left))
                if not chunk:
                    break
                left -= len(chunk)
        except Exception:
            self.h.close_connection = True
        self.body_done = True
        self.read_n = self.clen
        self.h.body_read = self.read_n

    def get(self, key, default=""):
        v = self.query.get(key, default)
        return v


class Handler(BaseHTTPRequestHandler):
    server_version = "BKDashboard"      # no version number: it only helps scanners
    sys_version = ""
    protocol_version = "HTTP/1.1"
    # Idle keep-alive lifetime. It must be long, and it must be advertised:
    # a browser throttles timers in background tabs, comes back after a minute
    # and reuses a socket the server has already dropped — the request is then
    # lost and the page sits on "加载中…". With Keep-Alive: timeout=N the
    # browser knows when the socket dies and opens a new one instead.
    timeout = 300
    keepalive_timeout = 300
    ws_active = False

    def setup(self):
        # One record per accepted TCP connection: the firewall takeover only
        # trusts a connection that was opened after its rules went live.
        super().setup()
        try:
            firewall.note_accept(self.client_address[0], self.client_address[1])
        except Exception:
            pass

    # ---------- misc ----------
    def client_ip(self):
        ip = self.client_address[0]
        # a dual stack socket hands us IPv4 clients as ::ffff:a.b.c.d
        if ip.startswith("::ffff:") and ip.count(".") == 3:
            ip = ip[7:]
        if ip in ("127.0.0.1", "::1"):
            fwd = self.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[0].strip()
        return ip

    def log_message(self, fmt, *args):
        if args and str(args[0]).startswith("5"):
            write_error_log("%s %s" % (self.client_ip(), fmt % args))

    # Keep-alive is deliberate: over the public internet every new connection
    # costs a handshake, and a burst of short-lived sockets is exactly what
    # makes intermediate NAT/firewalls drop SYNs — the request then hangs with
    # no answer at all. Request bodies are always drained (see Ctx.drain and
    # drain_leftover), so reusing a socket stays safe.
    def send_resp(self, r):
        if isinstance(r, StreamResp):
            return self.send_stream(r)
        body = r.body if isinstance(r.body, bytes) else str(r.body).encode()
        try:
            self.send_response(r.status)
            self.send_header("Content-Type", r.ctype)
            self.send_header("Content-Length", str(len(body)))
            # While a firewall takeover waits for proof of a NEW connection,
            # every response closes its socket.  An idle keep-alive socket would
            # otherwise let a blocked panel port look perfectly healthy.
            close_now = False
            try:
                close_now = firewall.should_close(self.client_ip())
            except Exception:
                close_now = False
            if close_now:
                self.send_header("Connection", "close")
                self.close_connection = True
            else:
                self.send_header("Keep-Alive", "timeout=%d" % self.keepalive_timeout)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            extra = {k.lower() for k in (r.headers or {})}
            if "x-frame-options" not in extra:
                self.send_header("X-Frame-Options", "DENY")
            if "content-security-policy" not in extra:
                self.send_header("Content-Security-Policy",
                                 "default-src 'self'; img-src 'self' data:; "
                                 "style-src 'self' 'unsafe-inline'; script-src 'self'; "
                                 "connect-src 'self' ws: wss:; frame-ancestors 'none'")
            for k, v in r.headers.items():
                if isinstance(v, (list, tuple)):   # multiple Set-Cookie values
                    for one in v:
                        self.send_header(k, one)
                else:
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD" and body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_stream(self, r):
        try:
            size = os.path.getsize(r.path)
            fname = quote(r.filename)
            self.send_response(r.status)
            self.send_header("Content-Type", r.ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + fname)
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in r.headers.items():
                if isinstance(v, (list, tuple)):   # multiple Set-Cookie values
                    for one in v:
                        self.send_header(k, one)
                else:
                    self.send_header(k, v)
            self.end_headers()
            with open(r.path, "rb") as f:
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError as e:
            write_error_log("stream %s: %s" % (r.path, e))

    # ---------- dispatch ----------
    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_HEAD(self):
        self.dispatch("GET")

    def dispatch(self, method):
        cfg = conf.load()
        entry = "/" + (cfg.get("entry") or "")
        if entry == "/":
            entry = ""      # no entry configured: everything lives at the root
        path = urlparse(self.path).path or "/"
        started = time.time()
        self.ws_active = False
        self.body_len = 0
        self.body_read = 0
        try:
            self.body_len = max(0, int(self.headers.get("Content-Length") or 0))
        except ValueError:
            self.body_len = 0
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            # we never decode chunked bodies, so this connection cannot be reused
            self.close_connection = True
        try:
            # The bare origin is not an entry point. Only a browser that already
            # logged in through the secret entry (bk_sid + bk_open) may use it;
            # everybody else gets a plain 404 — no login page, no JS, no CSS,
            # nothing that says a panel lives here.
            under = path.startswith(entry + "/")
            opened = False
            if not under and path != entry:
                opened = self.open_access()
                if not opened:
                    return self.not_found()
            # Region restriction runs only after the request has proved it knows
            # the entry (or is already logged in). Answering 403 to a wrong path
            # would tell a blocked region that a panel exists here; a plain 404
            # gives nothing away. It still covers the entry page, the static
            # files and every API call. `bk geo clear` over SSH is the way back
            # in if a rule ever locks the operator out.
            if not self.region_allowed():
                self.drain_leftover()
                return self.send_resp(Resp(b"Forbidden", status=403,
                                            ctype="text/plain; charset=utf-8"))
            if path == entry:
                self.send_response(302)
                self.send_header("Location", entry + "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            rel = path[len(entry) + 1:] if under else path[1:]
            if rel.startswith("static/") and ".." not in rel:
                return self.serve_static(rel[7:])
            if path in ("/", "/index.html", entry + "/", entry + "/index.html"):
                return self.serve_static("index.html")
            if rel == "api/health":
                # public on purpose (uptime probes): no version, no timestamps
                return self.send_resp(ok({"status": "ok"}))
            if not rel.startswith("api/"):
                return self.not_found()

            sid = self.cookie("bk_sid")
            if not opened:
                self.session = None
            req_path = "/" + rel
            matched = None
            for r in ROUTES:
                m = r["re"].match(req_path)
                if m and r["method"] == method:
                    matched = (r, m)
                    break
            if not matched:
                # still consume the body, otherwise keep-alive desyncs
                Ctx(self, {}).drain()
                write_error_log("route-miss %s %s routes=%d" % (method, req_path, len(ROUTES)))
                return self.send_resp(err("接口不存在", 404))
            r, m = matched
            sess = None
            if r["auth"]:
                idle = self.headers.get("X-BK-Idle") == "1"
                sess = self.session if opened else auth.touch(sid, activity=not idle)
                if not sess:
                    Ctx(self, {}).drain()
                    return self.send_resp(err("未登录或会话已超时", 401, login=True))
                self.session = sess
                try:
                    firewall.note_request(
                        self.client_ip(), self.client_address[1], authed=True,
                        sid=(self.session or {}).get("sid", ""),
                        peer_ip=self.client_address[0])
                except Exception:
                    pass
            if method == "POST" and r["hdr"]:
                if self.headers.get("X-BK") != "1":
                    Ctx(self, {}).drain()
                    return self.send_resp(err("请求被拒绝", 403))
            ctx = Ctx(self, m.groupdict())
            try:
                result = r["fn"](ctx)
            finally:
                if not self.ws_active:
                    ctx.drain()
            if result is WS_HANDLED:
                return
            if isinstance(result, (Resp, StreamResp)):
                resp = result
            elif result is None:
                resp = ok()
            else:
                resp = ok(result)
            self.send_resp(resp)
        except Exception as e:
            write_error_log("%s %s %s\n%s" % (self.client_ip(), method, path, traceback.format_exc()))
            if self.ws_active:
                self.close_connection = True
                return
            try:
                # details stay in the log, the client only learns that it failed
                self.send_resp(err("服务器内部错误", 500))
            except Exception:
                self.close_connection = True
        finally:
            if not self.ws_active:
                self.drain_leftover()
            cost = time.time() - started
            if cost > 1.5:
                write_error_log("[slow %.2fs] %s %s %s" % (cost, self.client_ip(), method, path))

    def drain_leftover(self):
        """Guarantee the socket is at a request boundary for keep-alive reuse."""
        if getattr(self, "body_read", 0) >= getattr(self, "body_len", 0):
            return
        left = self.body_len - self.body_read
        if left > 8 * 1024 * 1024:
            self.close_connection = True
            return
        try:
            while left > 0:
                chunk = self.rfile.read(min(65536, left))
                if not chunk:
                    self.close_connection = True
                    return
                left -= len(chunk)
        except Exception:
            self.close_connection = True

    def not_found(self):
        self.send_resp(Resp(b"Not Found", status=404, ctype="text/plain; charset=utf-8"))

    def region_allowed(self):
        """False only when a geo rule is on and this address is outside it."""
        try:
            from . import geo
            return geo.allowed(self.client_ip())
        except Exception as e:
            # never let a broken rule take the panel down: fail open and log
            write_error_log("geo check failed: %s" % e)
            return True

    def open_access(self):
        """Entry hidden? Accept requests if bk_sid + bk_open prove a live login."""
        sid = self.cookie("bk_sid")
        row = auth.open_session(sid, self.cookie("bk_open"))
        if not row:
            return False
        idle = self.headers.get("X-BK-Idle") == "1"
        self.session = auth.touch(sid, activity=not idle)
        return True

    def cookie(self, name):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    # ---------- static ----------
    def serve_static(self, rel):
        base = conf.WEB_DIR
        full = os.path.realpath(os.path.join(base, rel.replace("\\", "/")))
        if not full.startswith(os.path.realpath(base) + os.sep) or not os.path.isfile(full):
            return self.not_found()
        ext = os.path.splitext(full)[1].lower()
        ctype = CTYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        st = os.stat(full)
        etag = '"%x-%x"' % (int(st.st_mtime), st.st_size)
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        body = None
        use_gzip = "gzip" in (self.headers.get("Accept-Encoding") or "") and st.st_size > 2048 and ext in (
            ".html", ".js", ".css", ".json", ".svg", ".txt")
        key = (full, st.st_mtime, st.st_size)
        with STATIC_LOCK:
            cached = STATIC_CACHE.get(key)
        if cached:
            body = cached
        else:
            with open(full, "rb") as f:
                raw = f.read()
            body = {"raw": raw, "gz": gzip.compress(raw, 6) if use_gzip else None}
            with STATIC_LOCK:
                if len(STATIC_CACHE) > 64:
                    STATIC_CACHE.clear()
                STATIC_CACHE[key] = body
        payload = body["gz"] if (use_gzip and body.get("gz")) else body["raw"]
        headers = {"ETag": etag, "Cache-Control": "public, max-age=3600" if "v=" in (self.path or "") else "no-cache"}
        if use_gzip and body.get("gz"):
            headers["Content-Encoding"] = "gzip"
            headers["Vary"] = "Accept-Encoding"
        r = Resp(payload, ctype=ctype, headers=headers)
        self.send_resp(r)

    # ---------- websocket ----------
    def ws_upgrade(self):
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or "websocket" not in (self.headers.get("Upgrade") or "").lower():
            self.send_resp(err("需要 WebSocket 升级", 400))
            return None
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        self.ws_active = True
        self.wfile.flush()
        # pick up any frame bytes the client already sent along with the handshake
        early = b""
        read1 = getattr(self.rfile, "read1", None)
        if read1:
            try:
                self.connection.settimeout(0.02)
                try:
                    early = read1(65536) or b""
                except (socket.timeout, OSError):
                    early = b""
            finally:
                self.connection.settimeout(None)
        conn = WsConn(self.connection)
        if early:
            conn.buf.extend(early)
        return conn


class WsConn:
    """Minimal RFC6455 server-side connection."""

    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()
        self.closed = False
        sock.settimeout(0.2)

    def _recv_some(self):
        try:
            chunk = self.sock.recv(16384)
        except socket.timeout:
            return True
        except OSError:
            self.closed = True
            return False
        if not chunk:
            self.closed = True
            return False
        self.buf.extend(chunk)
        return True

    def _parse(self):
        buf = self.buf
        if len(buf) < 2:
            return None
        b0, b1 = buf[0], buf[1]
        opcode = b0 & 0x0F
        masked = b1 & 0x80
        ln = b1 & 0x7F
        idx = 2
        if ln == 126:
            if len(buf) < 4:
                return None
            ln = struct.unpack("!H", bytes(buf[2:4]))[0]
            idx = 4
        elif ln == 127:
            if len(buf) < 10:
                return None
            ln = struct.unpack("!Q", bytes(buf[2:10]))[0]
            idx = 10
        if ln > 8 * 1024 * 1024:
            self.closed = True
            return None
        mask = None
        if masked:
            if len(buf) < idx + 4:
                return None
            mask = bytes(buf[idx:idx + 4])
            idx += 4
        if len(buf) < idx + ln:
            return None
        payload = bytes(buf[idx:idx + ln])
        del buf[:idx + ln]
        if mask:
            payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        return opcode, payload

    def poll(self):
        """Non-blocking-ish read: one recv attempt, returns (opcode, payload) or None."""
        msg = self._parse()
        while msg:
            opcode, payload = msg
            if opcode == 0x9:
                self.send(0xA, payload)
                msg = self._parse()
                continue
            if opcode == 0x8:
                self.closed = True
                return None
            return opcode, payload
        try:
            chunk = self.sock.recv(16384)
        except socket.timeout:
            return None
        except OSError:
            self.closed = True
            return None
        if not chunk:
            self.closed = True
            return None
        self.buf.extend(chunk)
        return self.poll_once()

    def poll_once(self):
        msg = self._parse()
        if not msg:
            return None
        opcode, payload = msg
        if opcode == 0x9:
            self.send(0xA, payload)
            return None
        if opcode == 0x8:
            self.closed = True
            return None
        return opcode, payload

    def send(self, opcode, data):
        if self.closed:
            return
        if isinstance(data, str):
            data = data.encode("utf-8")
        n = len(data)
        hdr = bytearray([0x80 | opcode])
        if n < 126:
            hdr.append(n)
        elif n < 65536:
            hdr.append(126)
            hdr.extend(struct.pack("!H", n))
        else:
            hdr.append(127)
            hdr.extend(struct.pack("!Q", n))
        try:
            self.sock.sendall(bytes(hdr) + data)
        except OSError:
            self.closed = True

    def send_json(self, obj):
        self.send(0x1, json.dumps(obj, ensure_ascii=False))

    def close(self):
        if not self.closed:
            try:
                self.send(0x8, b"")
            except Exception:
                pass
        self.closed = True
        # Tear the socket down right away: a websocket whose peer vanished
        # would otherwise sit in the browser's connection pool as a live but
        # useless socket, and the next plain request that lands on it hangs.
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256
    address_family = socket.AF_INET

    def process_request_thread(self, request, client_address):
        # one SQLite handle per thread: hand it back when the thread is done,
        # otherwise every finished request leaks a file descriptor
        try:
            ThreadingHTTPServer.process_request_thread(self, request, client_address)
        finally:
            try:
                from . import db
                db.close_local()
            except Exception:
                pass


class Server6(Server):
    """Same server on IPv6. With IPV6_V6ONLY off a wildcard bind also accepts
    IPv4 clients as ::ffff:a.b.c.d, so one socket serves both families.

    The option has to be set before bind(), which is why it lives in
    server_bind() and not after construction.
    """
    address_family = socket.AF_INET6

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except (OSError, AttributeError):
            pass
        Server.server_bind(self)


def _make_server(host, port):
    """Return (server, description).

    A wildcard bind means "every address", so we listen on :: with V6ONLY off
    and get IPv4 and IPv6 from one socket. If the kernel has IPv6 disabled we
    fall back to 0.0.0.0 rather than refusing to start. An explicit address
    picks its family from the literal itself.
    """
    host = (host or "").strip()
    if host in ("", "0.0.0.0", "::", "*"):
        try:
            return Server6(("::", port), Handler), "IPv4 + IPv6"
        except OSError as e:
            write_error_log("ipv6 listen unavailable (%s), falling back to IPv4" % e)
        return Server(("0.0.0.0", port), Handler), "IPv4 only"
    cls = Server6 if ":" in host else Server
    return cls((host, port), Handler), ("IPv6" if ":" in host else "IPv4")


def serve(host, port):
    write_error_log("start v%s routes=%d" % (__version__, len(ROUTES)))
    httpd, family = _make_server(host, port)
    sys.stderr.write("BKDashboard listening on %s:%d (%s)\n" % (host or "::", port, family))
    sys.stderr.flush()
    httpd.serve_forever(poll_interval=0.5)
