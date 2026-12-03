"""Kindle Codex Panel HTTP service with a Kobo Desk Pet browser view."""

import argparse
from datetime import datetime
import hashlib
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import threading
from typing import Any, Callable, Dict, Iterable, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit
import uuid
from zoneinfo import ZoneInfo

from .account import AccountPoller, ThreadNamePoller
from .agents import WaitingProject
from .boboview import SETTINGS as MARKET_SETTINGS, QuoteError, Watchlist, WatchlistConflict
from .kobo_ui import BUILTIN, kobo_asset, kobo_status
from .kobo_reconnect import ASSETS as RECONNECT_ASSETS
from .i18n import LANGUAGES, ZH, language_code
from .kobo_fullscreen import PETS as FULLSCREEN_PETS, frame_pbm, reply_layout
from .model import InvalidEvent, StateStore
from .peering import FederatedStore, PEER_PATH, PeerPoller, load_peer_key, peer_payload
from .rendering import (
    PW4_REGION_RECTS,
    clock_revision,
    render_clock_png,
    render_html,
    render_png,
    render_pw4_regions,
)


MAX_EVENT_BYTES = 32 * 1024
DISCOVERY_PORT = 8788
DISCOVERY_REQUEST = b"KCP_DISCOVER_V1\n"
TOKEN_PATTERN = re.compile(r"[0-9]{4}")
TASK_PATTERN = re.compile(r"[0-9A-Fa-f]{4}")
TASKS_PER_PAGE = 4
RFC1918_NETWORKS = tuple(
    ipaddress.ip_network(value)
    for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def _is_loopback(address: str) -> bool:
    if address.startswith("::ffff:"):
        address = address[7:]
    try:
        return address in {"127.0.0.1", "::1"} or socket.inet_pton(socket.AF_INET, address)[0] == 127
    except OSError:
        return False


def _trusted_reader_networks(
    values: Optional[Iterable[str]],
) -> Tuple[ipaddress.IPv4Network, ...]:
    networks = []
    for value in values or ():
        try:
            network = ipaddress.ip_network(value, strict=True)
        except ValueError as error:
            raise ValueError("trusted reader network must be a canonical IPv4 CIDR") from error
        if not isinstance(network, ipaddress.IPv4Network):
            raise ValueError("trusted reader network must use IPv4")
        if (
            not any(network.subnet_of(private) for private in RFC1918_NETWORKS)
            or network.is_loopback
            or network.is_link_local
            or network.is_multicast
            or network.prefixlen < 16
        ):
            raise ValueError("trusted reader network must be a bounded private IPv4 CIDR")
        networks.append(network)
    return tuple(networks)


def _read_address_allowed(
    address: str,
    exact_addresses: Optional[Iterable[str]],
    networks: Optional[Iterable[ipaddress.IPv4Network]],
) -> bool:
    if exact_addresses is None and networks is None:
        return True
    if _is_loopback(address):
        return True
    if address.startswith("::ffff:"):
        address = address[7:]
    if exact_addresses is not None and address in exact_addresses:
        return True
    try:
        candidate = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(candidate in network for network in networks or ())


def _load_device_key(path: str) -> bytes:
    key_path = Path(path)
    if key_path.is_symlink() or not key_path.is_file():
        raise ValueError("device key file must be a regular file")
    if stat.S_IMODE(key_path.stat().st_mode) & 0o077:
        raise ValueError("device key file permissions must not allow group or other access")
    try:
        value = key_path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as error:
        raise ValueError("device key file is unreadable") from error
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("device key must contain exactly 64 lowercase hex characters")
    return bytes.fromhex(value)


def _authenticated_private_reader(
    address: str, authorization: Optional[str], device_key: Optional[bytes]
) -> bool:
    if device_key is None or authorization is None:
        return False
    if address.startswith("::ffff:"):
        address = address[7:]
    try:
        candidate = ipaddress.ip_address(address)
    except ValueError:
        return False
    if not isinstance(candidate, ipaddress.IPv4Address) or not any(
        candidate in network for network in RFC1918_NETWORKS
    ):
        return False
    try:
        supplied = authorization.encode("ascii")
    except UnicodeEncodeError:
        return False
    expected = b"Bearer " + device_key.hex().encode("ascii")
    return hmac.compare_digest(supplied, expected)


def _discovery_response(source: Optional[str], address: str, port: int, token: str) -> bytes:
    label = source or "mac"
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,32}", label):
        label = "mac"
    candidate = ipaddress.ip_address(address)
    if not isinstance(candidate, ipaddress.IPv4Address) or not any(
        candidate in network for network in RFC1918_NETWORKS
    ):
        raise ValueError("discovery address must be RFC1918 IPv4")
    return (
        "KCP_ENDPOINT_V1 %s http://%s:%d/panel/%s\n"
        % (label, candidate, port, token)
    ).encode("ascii")


def _route_address_for_reader(address: str) -> str:
    try:
        reader = ipaddress.ip_address(address)
    except ValueError as error:
        raise ValueError("reader address must be RFC1918 IPv4") from error
    if not isinstance(reader, ipaddress.IPv4Address) or not any(
        reader in network for network in RFC1918_NETWORKS
    ):
        raise ValueError("reader address must be RFC1918 IPv4")

    route = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        route.connect((str(reader), 9))
        local_address = route.getsockname()[0]
    finally:
        route.close()

    local = ipaddress.ip_address(local_address)
    if not isinstance(local, ipaddress.IPv4Address) or not any(
        local in network for network in RFC1918_NETWORKS
    ):
        raise ValueError("route address must be RFC1918 IPv4")
    return str(local)


class DiscoveryResponder:
    def __init__(self, port: int, http_port: int, token: str, source: Optional[str]):
        self.port = port
        self.http_port = http_port
        self.token = token
        self.source = source
        self._socket: Optional[socket.socket] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        listener.settimeout(0.5)
        listener.bind(("0.0.0.0", self.port))
        self._socket = listener
        self._thread = threading.Thread(
            target=self._run, name="kcp-discovery", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        assert self._socket is not None
        while not self._stop.is_set():
            try:
                data, peer = self._socket.recvfrom(128)
            except socket.timeout:
                continue
            except OSError:
                return
            if data != DISCOVERY_REQUEST:
                continue
            try:
                route = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    route.connect((peer[0], peer[1]))
                    local_address = route.getsockname()[0]
                finally:
                    route.close()
                response = _discovery_response(
                    self.source, local_address, self.http_port, self.token
                )
            except (OSError, ValueError):
                continue
            try:
                self._socket.sendto(response, peer)
            except OSError:
                continue

    def stop(self) -> None:
        self._stop.set()
        if self._socket is not None:
            self._socket.close()
        if self._thread is not None:
            self._thread.join(timeout=2)


def _dimension(query: Dict[str, Any], key: str, default: int) -> int:
    try:
        value = int(query.get(key, [str(default)])[0])
    except (TypeError, ValueError):
        value = default
    return max(320, min(value, 1600))


def _clock_dimension(query: Dict[str, Any], key: str, default: int) -> int:
    try:
        value = int(query.get(key, [str(default)])[0])
    except (TypeError, ValueError):
        value = default
    limits = (320, 1600) if key == "w" else (64, 256)
    return max(limits[0], min(value, limits[1]))


def _task_page(query: Dict[str, Any], task_count: int) -> int:
    try:
        page = int(query.get("page", ["0"])[0])
    except (TypeError, ValueError):
        page = 0
    max_page = max(0, (task_count - 1) // TASKS_PER_PAGE)
    return max(0, min(page, max_page))


def _focus_task(query: Dict[str, Any]) -> str:
    value = query.get("focus", [""])[0]
    return value.upper() if isinstance(value, str) and TASK_PATTERN.fullmatch(value) else ""


def _source_filter(query: Dict[str, Any]) -> str:
    value = query.get("source", ["all"])[0]
    if not isinstance(value, str) or not re.fullmatch(r"(?:all|[A-Za-z0-9._-]{1,32})", value):
        return "all"
    return value


def _snapshot(store: Any, source_filter: str = "all", focus_task: str = ""):
    if isinstance(store, FederatedStore):
        return store.snapshot(source_filter=source_filter, focus_task=focus_task)
    return store.snapshot(focus_task=focus_task or None)


def _revision_matches(query: Dict[str, Any], revision: int) -> bool:
    values = query.get("revision")
    if values is None:
        return True
    return len(values) == 1 and values[0] == str(revision)


def _task_map(snapshot: Any, query: Dict[str, Any]) -> Tuple[int, Tuple[str, ...]]:
    page = _task_page(query, len(snapshot.sessions))
    focus_task = _focus_task(query)
    if focus_task:
        for index, session in enumerate(snapshot.sessions):
            if session.task == focus_task:
                page = index // TASKS_PER_PAGE
                break
    start = page * TASKS_PER_PAGE
    tasks = tuple(
        session.task for session in snapshot.sessions[start : start + TASKS_PER_PAGE]
    )
    return page, tasks


def _generate_token() -> str:
    return "%04d" % secrets.randbelow(10000)


def make_handler(
    store: Any,
    panel_token: str,
    instance_id: Optional[str] = None,
    allowed_read_addresses: Optional[Iterable[str]] = None,
    allowed_read_networks: Optional[Iterable[ipaddress.IPv4Network]] = None,
    device_key: Optional[bytes] = None,
    peer_key: Optional[bytes] = None,
    event_refresh: Optional[Callable[[], None]] = None,
    waiting_project: Optional[Callable[[], Optional[WaitingProject]]] = None,
    watchlist: Optional[Watchlist] = None,
    windows_status: Optional[dict] = None,
    desk_note: Optional[Callable[[], str]] = None,
    language_preference: Optional[Callable[[], str]] = None,
    usage=None,
    kobo_lan=None,
):
    def language():
        return language_code(language_preference()) if language_preference is not None else ZH

    panel_prefix = "/panel/%s/" % panel_token
    panel_prefix_bytes = panel_prefix.encode("utf-8")
    server_instance = instance_id or uuid.uuid4().hex[:12]
    allowed_read = (
        frozenset(allowed_read_addresses)
        if allowed_read_addresses is not None
        else None
    )
    allowed_networks = (
        tuple(allowed_read_networks)
        if allowed_read_networks is not None
        else None
    )
    region_cache: Dict[Tuple[Any, ...], Dict[str, Tuple[str, bytes]]] = {}
    region_cache_lock = threading.Lock()
    last_kobo_image = None

    def region_payloads(
        snapshot: Any, page: int, minute: str
    ) -> Dict[str, Tuple[str, bytes]]:
        key = (
            snapshot.source,
            snapshot.selected_source,
            snapshot.focus_task,
            snapshot.revision,
            page,
            minute,
        )
        with region_cache_lock:
            cached = region_cache.get(key)
        if cached is not None:
            return cached
        rendered_at = datetime.strptime(minute, "%Y%m%d%H%M").replace(
            tzinfo=ZoneInfo("Asia/Shanghai")
        )
        payloads = {
            name: (hashlib.sha256(body).hexdigest(), body)
            for name, body in render_pw4_regions(
                snapshot, now=rendered_at, task_page=page
            ).items()
        }
        with region_cache_lock:
            region_cache[key] = payloads
            while len(region_cache) > 8:
                region_cache.pop(next(iter(region_cache)))
        return payloads

    class PanelHandler(BaseHTTPRequestHandler):
        server_version = "KindleCodexPanel/0.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Default access logs would persist the secret path token.
            return

        def _send(
            self,
            status: HTTPStatus,
            body: bytes,
            content_type: str,
            extra_headers: Optional[Dict[str, str]] = None,
        ) -> None:
            self.send_response(status.value)
            headers = {
                "Content-Type": content_type,
                "Content-Length": str(len(body)),
                "Cache-Control": "no-store, max-age=0",
                "X-Content-Type-Options": "nosniff",
                **(extra_headers or {}),
            }
            for key, value in headers.items():
                self.send_header(key, value)
            if getattr(self, "kobo_nonce", None):
                wire = b"".join(self._headers_buffer[1:])
                self.send_header("X-Bobo-Proof", kobo_lan.reply(self.kobo_nonce, status.value, wire, body))
            self.end_headers()
            self.wfile.write(body)

        def _not_found(self) -> None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n", "text/plain; charset=utf-8")

        def _revision_conflict(self) -> None:
            self._send(
                HTTPStatus.CONFLICT,
                b"revision changed\n",
                "text/plain; charset=utf-8",
            )

        def _read_allowed(self) -> bool:
            if kobo_lan is not None:
                return _is_loopback(self.client_address[0]) or kobo_lan.allows(self.client_address[0])
            return _read_address_allowed(
                self.client_address[0], allowed_read, allowed_networks
            ) or _authenticated_private_reader(
                self.client_address[0], self.headers.get("Authorization"), device_key
            )

        def _market_local(self) -> bool:
            port = self.server.server_port
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if port == 80:
                allowed.update(("127.0.0.1", "localhost"))
            return _is_loopback(self.client_address[0]) and self.headers.get("Host") in allowed

        def _market_json(self, status, value):
            self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _observe_kobo_image(self):
            nonlocal last_kobo_image
            if windows_status is not None and not _is_loopback(self.client_address[0]):
                last_kobo_image = datetime.now().astimezone().isoformat(timespec="seconds")

        def _market_save(self):
            if not self._market_local() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
                self._market_json(HTTPStatus.FORBIDDEN, {"error": "只允許由 Windows 本機同源頁面儲存。"})
                return
            if self.headers.get("Content-Type", "").partition(";")[0].strip().lower() != "application/json":
                self._market_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "清單格式錯誤。"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = 0
            if not 2 <= size <= 8192:
                self._market_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "清單格式錯誤。"})
                return
            try:
                self.connection.settimeout(5)
                raw = json.loads(self.rfile.read(size))
                revision = raw.get("revision") if isinstance(raw, dict) else None
                if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision):
                    self._market_json(HTTPStatus.PRECONDITION_REQUIRED, {"error": "請重新載入設定頁後再儲存。"})
                    return
                watchlist.save(raw.get("items"), revision)
            except WatchlistConflict as error:
                self._market_json(HTTPStatus.CONFLICT, {"error": str(error)})
            except QuoteError as error:
                self._market_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)})
            except (ValueError, RecursionError):
                self._market_json(HTTPStatus.BAD_REQUEST, {"error": "清單格式錯誤。"})
            except OSError:
                self._market_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "無法寫入自選清單。"})
            else:
                self._market_json(HTTPStatus.OK, watchlist.settings())

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            path = unquote(parsed.path)
            self.kobo_nonce = None
            if path == "/internal/windows-status" and windows_status is not None:
                if not self._market_local() or self.headers.get("Origin") is not None:
                    self._not_found()
                else:
                    self._market_json(HTTPStatus.OK, {
                        **windows_status,
                        **({"address": kobo_lan.address(), "native_reconnect": True} if kobo_lan else {}),
                        "application": "boboCoding", "pid": os.getpid(),
                        "preview_path": panel_prefix + "kobo/", "last_kobo_image": last_kobo_image,
                        "markets": watchlist.activity() if watchlist is not None else {},
                    })
                return
            if watchlist is not None and path in ("/boboview/", "/boboview/watchlist"):
                if not self._market_local():
                    self._not_found()
                elif path == "/boboview/":
                    self._send(HTTPStatus.OK, MARKET_SETTINGS.read_bytes(), "text/html; charset=utf-8",
                               {"X-Frame-Options": "DENY"})
                else:
                    self._market_json(HTTPStatus.OK, watchlist.settings())
                return
            if path == PEER_PATH:
                if not _authenticated_private_reader(
                    self.client_address[0],
                    self.headers.get("Authorization"),
                    peer_key,
                ):
                    self._not_found()
                    return
                local_snapshot = (
                    store.local_snapshot()
                    if isinstance(store, FederatedStore)
                    else store.snapshot()
                )
                self._send(
                    HTTPStatus.OK,
                    peer_payload(local_snapshot),
                    "application/json; charset=utf-8",
                )
                return
            if not self._read_allowed():
                self._not_found()
                return
            if path == "/healthz":
                snapshot = _snapshot(store)
                body = json.dumps(
                    {
                        "ok": True,
                        "revision": snapshot.revision,
                        "freshness": snapshot.freshness,
                        "sources": {
                            item.source: item.freshness for item in snapshot.sources
                        },
                    },
                    separators=(",", ":"),
                ).encode("utf-8")
                self._send(HTTPStatus.OK, body, "application/json; charset=utf-8")
                return

            if path.startswith("/_bobo/kobo/"):
                suffix = path[len("/_bobo/"):]
                if kobo_lan is not None and suffix[len("kobo/"):] in RECONNECT_ASSETS:
                    self.kobo_nonce = kobo_lan.authorize(
                        self.path, self.headers.get("Host", ""), self.headers.get("If-None-Match", ""),
                        self.headers.get("X-Bobo-Proof"), self.client_address[0], self.server.server_port,
                    )
                if self.kobo_nonce is None:
                    self._not_found()
                    return
            else:
                # Compare the full prefix before routing so invalid tokens all return 404.
                candidate = path[: len(panel_prefix)].encode("utf-8")
                if not hmac.compare_digest(candidate, panel_prefix_bytes):
                    self._not_found()
                    return
                suffix = path[len(panel_prefix):]
            if suffix == "kobo":
                self._send(HTTPStatus.FOUND, b"", "text/plain", {"Location": panel_prefix + "kobo/"})
                return
            if suffix.startswith("kobo/"):
                asset_name = suffix[len("kobo/") :]
                query = parse_qs(parsed.query)
                requested = query.get("lang", [""])[0]
                if asset_name == "language.txt":
                    self._send(HTTPStatus.OK, (language() + "\n").encode("ascii"), "text/plain")
                    return
                # Legacy native clients only carry the Chinese offline artwork.
                locale = ZH
                if asset_name in {"status.json", "frame.pbm", "boboview.pbm", "boboview-detail.pbm"} and requested in LANGUAGES:
                    locale = requested
                elif asset_name in {"", "status.json"}:
                    locale = language()
                if asset_name == "boboview.pbm" and watchlist is not None:
                    tag, body, count, revision = watchlist.overview(locale)
                    current = self.headers.get("If-None-Match") == tag
                    self._send(HTTPStatus.NOT_MODIFIED if current else HTTPStatus.OK,
                               b"" if current else body, "image/x-portable-bitmap",
                               {"ETag": tag, "X-BoboView-Count": str(count), "X-BoboView-Revision": revision})
                    self._observe_kobo_image()
                    return
                if asset_name == "boboview-detail.pbm" and watchlist is not None:
                    slots, revisions = query.get("slot", []), query.get("revision", [])
                    if (len(slots) != 1 or not re.fullmatch(r"[0-5]", slots[0]) or len(revisions) != 1 or
                            not re.fullmatch(r"[0-9a-f]{64}", revisions[0])):
                        self._not_found()
                        return
                    detail = watchlist.detail(int(slots[0]), revisions[0], locale)
                    if detail is None:
                        self._not_found()
                        return
                    tag, body, pending = detail
                    current = self.headers.get("If-None-Match") == tag
                    self._send(HTTPStatus.NOT_MODIFIED if current else HTTPStatus.OK,
                               b"" if current else body, "image/x-portable-bitmap",
                               {"ETag": tag, "X-BoboView-Pending": "1" if pending else "0"})
                    self._observe_kobo_image()
                    return
                if asset_name in {"status.json", "frame.pbm"}:
                    pet_id = query.get("pet", [BUILTIN])[0]
                    inline_version = query.get("inline")
                    inline = asset_name == "frame.pbm" and inline_version in (["1"], ["2"])
                    compact = inline_version != ["2"]
                    note_toggle = inline and not compact and query.get("note") in (["0"], ["1"])
                    if asset_name == "frame.pbm" and pet_id not in FULLSCREEN_PETS:
                        self._not_found()
                        return
                    # Older Kobo builds can still name Rice when polling for a frame.
                    pet_id = BUILTIN
                    snapshot = _snapshot(store)
                    payload = kobo_status(
                        snapshot, lambda task: _snapshot(store, focus_task=task),
                        waiting_project() if waiting_project is not None else None,
                        inline_reply=inline,
                        desk_note=desk_note if inline and not compact else None,
                        note_toggle=note_toggle,
                        language=locale,
                        usage=usage.read if usage is not None and inline and not compact else None,
                    )
                    if asset_name == "status.json":
                        self._send(HTTPStatus.OK, payload, "application/json; charset=utf-8")
                        return
                    screen = json.loads(payload)
                    headers = {"X-Kobo-Pet-State": screen["status"]}
                    completion = screen["completion"]
                    if completion:
                        completion = hashlib.sha256(completion.encode("ascii")).hexdigest()[:16]
                        headers["X-Kobo-Pet-Completion"] = completion
                    has_note = note_toggle and completion and screen.get("desk_note")
                    show_note = bool(has_note and query.get("note") == ["1"] and
                                     query.get("reply") == [completion])
                    if has_note:
                        headers["X-Kobo-Desk-Note"] = "visible" if show_note else "available"
                    try:
                        layout = reply_layout(payload, compact=compact) if inline and screen.get("reply_full") else None
                        page = 0
                        if layout:
                            top, pages = layout
                            page = 1
                            wanted = query.get("page", [""])[0]
                            if query.get("reply") == [completion] and re.fullmatch(r"[1-9][0-9]{0,2}", wanted):
                                page = min(int(wanted), len(pages))
                            headers["X-Kobo-Reply-Page"] = f"{page}/{len(pages)};{top}"
                        view_key = f"{pet_id}:{page}:{compact}:{show_note}".encode("ascii")
                        tag = '"' + hashlib.sha256(payload + view_key).hexdigest() + '"'
                        headers["ETag"] = tag
                        current = self.headers.get("If-None-Match") == tag
                        frame = b"" if current else frame_pbm(
                            payload, pet_id, page, layout=layout, compact=compact, show_note=show_note)
                    except (ImportError, OSError, StopIteration):
                        self._send(HTTPStatus.SERVICE_UNAVAILABLE, b"fullscreen renderer unavailable\n", "text/plain")
                    else:
                        self._send(HTTPStatus.NOT_MODIFIED if current else HTTPStatus.OK,
                                   frame, "image/x-portable-bitmap", headers)
                        self._observe_kobo_image()
                    return
                asset = kobo_asset(asset_name, locale)
                if asset is None:
                    self._not_found()
                else:
                    body, content_type = asset
                    self._send(HTTPStatus.OK, body, content_type)
                return
            query = parse_qs(parsed.query)
            source_filter = _source_filter(query)
            base_snapshot = _snapshot(store, source_filter=source_filter)
            focus_task = _focus_task(query)
            snapshot = (
                _snapshot(
                    store,
                    source_filter=source_filter,
                    focus_task=focus_task,
                )
                if focus_task
                else base_snapshot
            )
            if suffix in {"", "index.html"}:
                self._send(HTTPStatus.OK, render_html(snapshot), "text/html; charset=utf-8")
            elif suffix == "revision.txt":
                self._send(
                    HTTPStatus.OK,
                    (str(snapshot.revision) + "\n").encode("ascii"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "native-revision.txt":
                value = "%s:%s:%d\n" % (
                    snapshot.source,
                    server_instance,
                    snapshot.revision,
                )
                self._send(
                    HTTPStatus.OK,
                    value.encode("ascii", "replace"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "status.txt":
                if not _revision_matches(query, snapshot.revision):
                    self._revision_conflict()
                    return
                self._send(
                    HTTPStatus.OK,
                    (snapshot.status + "\n").encode("ascii"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "pet-state.txt":
                all_snapshot = _snapshot(store)
                if not _revision_matches(query, all_snapshot.revision):
                    self._revision_conflict()
                    return
                value = "%s %s\n" % (
                    all_snapshot.pet_status,
                    all_snapshot.pet_event or "-",
                )
                self._send(
                    HTTPStatus.OK,
                    value.encode("ascii"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "task-count.txt":
                if not _revision_matches(query, base_snapshot.revision):
                    self._revision_conflict()
                    return
                self._send(
                    HTTPStatus.OK,
                    (str(len(base_snapshot.sessions)) + "\n").encode("ascii"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "source-map.txt":
                if not _revision_matches(query, base_snapshot.revision):
                    self._revision_conflict()
                    return
                all_snapshot = _snapshot(store)
                value = "all\n" + "".join(
                    "%s\n" % item.source for item in all_snapshot.sources
                )
                self._send(
                    HTTPStatus.OK,
                    value.encode("ascii", "replace"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "task-at.txt":
                if not _revision_matches(query, base_snapshot.revision):
                    self._revision_conflict()
                    return
                page = _task_page(query, len(base_snapshot.sessions))
                try:
                    slot = int(query.get("slot", ["-1"])[0])
                except (TypeError, ValueError):
                    slot = -1
                index = page * TASKS_PER_PAGE + slot
                if slot not in range(TASKS_PER_PAGE) or index >= len(base_snapshot.sessions):
                    self._not_found()
                    return
                self._send(
                    HTTPStatus.OK,
                    (base_snapshot.sessions[index].task + "\n").encode("ascii"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "task-map.txt":
                if not _revision_matches(query, base_snapshot.revision):
                    self._revision_conflict()
                    return
                page, tasks = _task_map(base_snapshot, query)
                value = "page=%d\n%s" % (
                    page,
                    "".join("%s\n" % task for task in tasks),
                )
                self._send(
                    HTTPStatus.OK,
                    value.encode("ascii"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "routed-endpoint.txt":
                reader = query.get("reader", [""])[0]
                if not isinstance(reader, str):
                    self._not_found()
                    return
                try:
                    route_address = _route_address_for_reader(reader)
                except (OSError, ValueError):
                    self._not_found()
                    return
                endpoint = "http://%s:%d/panel/%s\n" % (
                    route_address,
                    self.server.server_port,
                    panel_token,
                )
                self._send(
                    HTTPStatus.OK,
                    endpoint.encode("ascii"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "clock-revision.txt":
                self._send(
                    HTTPStatus.OK,
                    (clock_revision() + "\n").encode("ascii"),
                    "text/plain; charset=ascii",
                )
            elif suffix == "state.json":
                body = json.dumps(
                    snapshot.as_dict(), separators=(",", ":"), ensure_ascii=True
                ).encode("utf-8")
                self._send(
                    HTTPStatus.OK, body, "application/json; charset=utf-8"
                )
            elif suffix == "frame.png":
                if not _revision_matches(query, snapshot.revision):
                    self._revision_conflict()
                    return
                width = _dimension(query, "w", 800)
                height = _dimension(query, "h", 600)
                page = _task_page(query, len(base_snapshot.sessions))
                rendered_at = None
                requested_clock = query.get("clock", [None])[0]
                if requested_clock is not None:
                    if not isinstance(requested_clock, str) or not re.fullmatch(
                        r"[0-9]{12}", requested_clock
                    ):
                        self._not_found()
                        return
                    try:
                        rendered_at = datetime.strptime(
                            requested_clock, "%Y%m%d%H%M"
                        ).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
                    except ValueError:
                        self._not_found()
                        return
                self._send(
                    HTTPStatus.OK,
                    render_png(
                        snapshot,
                        width,
                        height,
                        now=rendered_at,
                        task_page=page,
                    ),
                    "image/png",
                    {
                        "ETag": '"rev-%d-%dx%d-s%s-p%d-f%s"'
                        % (
                            snapshot.revision,
                            width,
                            height,
                            snapshot.selected_source,
                            page,
                            snapshot.focus_task or "auto",
                        )
                    },
                )
            elif suffix in {"regions.txt", "region.png"}:
                if not _revision_matches(query, snapshot.revision):
                    self._revision_conflict()
                    return
                minute = query.get("clock", [clock_revision()])[0]
                if not isinstance(minute, str) or not re.fullmatch(
                    r"[0-9]{12}", minute
                ):
                    self._not_found()
                    return
                try:
                    page = _task_page(query, len(base_snapshot.sessions))
                    payloads = region_payloads(snapshot, page, minute)
                except ValueError:
                    self._not_found()
                    return
                if suffix == "regions.txt":
                    lines = ["KCP_REGIONS_V1 %s" % minute]
                    lines.extend(
                        "%s=%s" % (name, payloads[name][0])
                        for name in PW4_REGION_RECTS
                    )
                    self._send(
                        HTTPStatus.OK,
                        ("\n".join(lines) + "\n").encode("ascii"),
                        "text/plain; charset=ascii",
                    )
                    return
                name = query.get("name", [""])[0]
                if name not in PW4_REGION_RECTS:
                    self._not_found()
                    return
                digest, body = payloads[name]
                self._send(
                    HTTPStatus.OK,
                    body,
                    "image/png",
                    {"ETag": '"sha256-%s"' % digest},
                )
            elif suffix == "clock.png":
                query = parse_qs(parsed.query)
                width = _clock_dimension(query, "w", 1008)
                height = _clock_dimension(query, "h", 96)
                minute = clock_revision()
                self._send(
                    HTTPStatus.OK,
                    render_clock_png(snapshot, width, height),
                    "image/png",
                    {
                        "ETag": '"clock-%d-%s-%dx%d"'
                        % (snapshot.revision, minute, width, height)
                    },
                )
            else:
                self._not_found()

        def do_POST(self) -> None:
            if watchlist is not None and urlsplit(self.path).path == "/boboview/watchlist":
                self._market_save()
                return
            if urlsplit(self.path).path != "/internal/events":
                self._not_found()
                return
            if not _is_loopback(self.client_address[0]):
                self._send(HTTPStatus.FORBIDDEN, b"loopback only\n", "text/plain; charset=utf-8")
                return
            if self.headers.get("Origin") is not None:
                self._send(HTTPStatus.FORBIDDEN, b"browser origins denied\n", "text/plain; charset=utf-8")
                return
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, b"application/json required\n", "text/plain; charset=utf-8")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length < 2 or length > MAX_EVENT_BYTES:
                self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"invalid body size\n", "text/plain; charset=utf-8")
                return
            try:
                event = json.loads(self.rfile.read(length).decode("utf-8"))
                snapshot = store.apply_event(event)
            except (UnicodeDecodeError, json.JSONDecodeError, InvalidEvent) as exc:
                body = json.dumps({"ok": False, "error": str(exc)}, separators=(",", ":")).encode("utf-8")
                self._send(HTTPStatus.UNPROCESSABLE_ENTITY, body, "application/json; charset=utf-8")
                return
            if (
                event_refresh is not None
                and event.get("hook_event_name")
                in {"SessionStart", "UserPromptSubmit"}
            ):
                try:
                    event_refresh()
                except Exception:
                    # Name enrichment is best effort and must never block Hooks.
                    pass
            if usage is not None:
                usage.event(event)
            body = json.dumps(
                {"ok": True, "revision": snapshot.revision}, separators=(",", ":")
            ).encode("utf-8")
            self._send(HTTPStatus.ACCEPTED, body, "application/json; charset=utf-8")

    return PanelHandler


class PanelHTTPServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            # Windows SO_REUSEADDR can let another panel listen on the same port.
            self.allow_reuse_address = False
            self.allow_reuse_port = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def build_server(
    host: str,
    port: int,
    token: str,
    store: Optional[Any] = None,
    allowed_read_addresses: Optional[Iterable[str]] = None,
    allowed_read_networks: Optional[Iterable[ipaddress.IPv4Network]] = None,
    device_key: Optional[bytes] = None,
    peer_key: Optional[bytes] = None,
    event_refresh: Optional[Callable[[], None]] = None,
    waiting_project: Optional[Callable[[], Optional[WaitingProject]]] = None,
    watchlist: Optional[Watchlist] = None,
    windows_status: Optional[dict] = None,
    desk_note: Optional[Callable[[], str]] = None,
    language_preference: Optional[Callable[[], str]] = None,
    usage=None,
    kobo_lan=None,
) -> ThreadingHTTPServer:
    server = PanelHTTPServer(
        (host, port),
        make_handler(
            store or StateStore(),
            token,
            allowed_read_addresses=allowed_read_addresses,
            allowed_read_networks=allowed_read_networks,
            device_key=device_key,
            peer_key=peer_key,
            event_refresh=event_refresh,
            waiting_project=waiting_project,
            watchlist=watchlist,
            windows_status=windows_status,
            desk_note=desk_note,
            language_preference=language_preference,
            usage=usage,
            kobo_lan=kobo_lan,
        ),
    )
    server.daemon_threads = True
    return server


def _demo(store: StateStore) -> None:
    store.apply_event(
        {
            "hook_event_name": "PanelUpdate",
            "status": "working",
            "project": "kindle-codex-panel",
            "title": "Build browser proof of concept",
            "steps": [
                {"label": "Start local service", "state": "done"},
                {"label": "Open panel on Kindle", "state": "active"},
                {"label": "Record viewport size", "state": "pending"},
            ],
            "tests": "local checks passed",
        }
    )


def main(
    argv: Optional[Any] = None,
    *,
    on_ready: Optional[Callable[[int, str], None]] = None,
    waiting_project: Optional[Callable[[], Optional[WaitingProject]]] = None,
    watchlist: Optional[Watchlist] = None,
    windows_status: Optional[dict] = None,
    desk_note: Optional[Callable[[], str]] = None,
    language_preference: Optional[Callable[[], str]] = None,
    usage=None,
    kobo_lan=None,
) -> int:
    parser = argparse.ArgumentParser(description="Run the Kindle Codex Panel service")
    parser.add_argument("--host", default="127.0.0.1", help="listen address; use 0.0.0.0 for trusted LAN")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--token", help="panel URL token; generated in memory when omitted")
    parser.add_argument("--ttl", type=int, default=120, help="seconds until state becomes stale")
    parser.add_argument("--completion-retention", type=int, default=600)
    parser.add_argument("--source", help="short Mac label displayed on Kindle")
    parser.add_argument(
        "--usb-only",
        action="store_true",
        help="allow remote reads only from the Kindle USB address",
    )
    parser.add_argument(
        "--trusted-reader-network",
        action="append",
        default=[],
        metavar="CIDR",
        help="also allow redacted panel reads from a bounded private IPv4 network",
    )
    parser.add_argument(
        "--authenticated-private-readers",
        action="store_true",
        help="allow dynamic RFC1918 readers only with the device bearer credential",
    )
    parser.add_argument(
        "--device-key-file",
        help="mode-600 file containing the 64-hex device credential",
    )
    parser.add_argument("--codex-bin", help="absolute Codex CLI path for account reads")
    parser.add_argument("--account-poll-seconds", type=int, default=300)
    parser.add_argument("--thread-poll-seconds", type=int, default=15)
    parser.add_argument("--discovery-port", type=int, default=DISCOVERY_PORT)
    parser.add_argument("--peer-key-file", help="mode-600 file containing the peer credential")
    parser.add_argument("--expected-peer-source", action="append", default=[])
    parser.add_argument("--peer-endpoint", action="append", default=[])
    parser.add_argument("--peer-cache-file")
    parser.add_argument("--peer-poll-seconds", type=float, default=5.0)
    parser.add_argument("--no-account", action="store_true")
    parser.add_argument("--demo", action="store_true", help="load safe simulated panel data")
    args = parser.parse_args(argv)

    token = args.token or _generate_token()
    if not TOKEN_PATTERN.fullmatch(token):
        parser.error("--token must contain exactly four ASCII digits")
    local_store = StateStore(
        ttl_seconds=args.ttl,
        completion_retention_seconds=args.completion_retention,
        source=args.source,
    )
    if args.demo:
        _demo(local_store)
    try:
        trusted_networks = _trusted_reader_networks(args.trusted_reader_network)
    except ValueError as error:
        parser.error(str(error))
    if args.authenticated_private_readers != bool(args.device_key_file):
        parser.error(
            "--authenticated-private-readers and --device-key-file must be used together"
        )
    try:
        device_key = _load_device_key(args.device_key_file) if args.device_key_file else None
    except ValueError as error:
        parser.error(str(error))
    try:
        peer_key = load_peer_key(args.peer_key_file) if args.peer_key_file else None
    except ValueError as error:
        parser.error(str(error))
    if (args.expected_peer_source or args.peer_endpoint or args.peer_cache_file) and peer_key is None:
        parser.error("peer configuration requires --peer-key-file")
    store = (
        FederatedStore(local_store, expected_sources=args.expected_peer_source)
        if peer_key is not None
        else local_store
    )
    restricted = args.usb_only or bool(trusted_networks) or device_key is not None
    allowed_read = ("192.168.15.244",) if args.usb_only else (() if restricted else None)
    allowed_networks = trusted_networks if restricted else None
    thread_poller = (
        ThreadNamePoller(
            store, args.codex_bin, interval_seconds=args.thread_poll_seconds
        )
        if args.codex_bin
        else None
    )
    server = build_server(
        args.host,
        args.port,
        token,
        store,
        allowed_read_addresses=allowed_read,
        allowed_read_networks=allowed_networks,
        device_key=device_key,
        peer_key=peer_key,
        event_refresh=(
            thread_poller.request_refresh if thread_poller is not None else None
        ),
        waiting_project=waiting_project,
        watchlist=watchlist,
        windows_status=windows_status,
        desk_note=desk_note,
        language_preference=language_preference,
        usage=usage,
        kobo_lan=kobo_lan,
    )
    poller = None
    responder = None
    peer_poller = None
    if device_key is not None:
        responder = DiscoveryResponder(
            args.discovery_port, server.server_port, token, args.source
        )
        try:
            responder.start()
        except OSError:
            server.server_close()
            return 1
    if peer_key is not None:
        peer_poller = PeerPoller(
            store,
            peer_key,
            local_store.snapshot().source,
            server.server_port,
            expected_sources=args.expected_peer_source,
            static_endpoints=args.peer_endpoint,
            cache_file=Path(args.peer_cache_file) if args.peer_cache_file else None,
            interval_seconds=args.peer_poll_seconds,
        )
        peer_poller.start()
    if args.codex_bin:
        if not args.no_account:
            poller = AccountPoller(
                store, args.codex_bin, interval_seconds=args.account_poll_seconds
            )
            poller.start()
        if thread_poller is not None:
            thread_poller.start()
    try:
        if kobo_lan is not None:
            kobo_lan.start(server.server_port)
        if usage is not None:
            usage.start()
        if watchlist is not None:
            watchlist.start()
        if on_ready is None:
            display_host = "127.0.0.1" if args.host == "0.0.0.0" else args.host
            print("Kindle Codex Panel listening on http://%s:%d/panel/%s/" % (display_host, server.server_port, token))
            print("Kobo Desk Pet: http://%s:%d/panel/%s/kobo/" % (display_host, server.server_port, token), flush=True)
        else:
            on_ready(server.server_port, token)
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if kobo_lan is not None:
            kobo_lan.stop()
        if usage is not None:
            usage.stop()
        if watchlist is not None:
            watchlist.stop()
        if poller is not None:
            poller.stop()
        if thread_poller is not None:
            thread_poller.stop()
        if responder is not None:
            responder.stop()
        if peer_poller is not None:
            peer_poller.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
