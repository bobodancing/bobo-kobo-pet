"""Scoped discovery and authenticated native Kobo requests for the Windows panel."""

from hashlib import sha256
import hmac
import ipaddress
import os
from pathlib import Path
import re
import secrets
import socket
from subprocess import SubprocessError
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread
from time import monotonic

from .windows_settings import dpapi


PORT = 8794
KEY_FILE = "kobo-reconnect.key"
ASSETS = frozenset(("language.txt", "status.json", "frame.pbm", "boboview.pbm", "boboview-detail.pbm"))
HEX32 = re.compile(rb"[0-9a-f]{32}")
HEX64 = re.compile(rb"[0-9a-f]{64}")
PRIVATE = tuple(ipaddress.IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def bounded_interface(value):
    interface = ipaddress.IPv4Interface(value)
    if interface.network.prefixlen < 16 or not any(interface.network.subnet_of(net) for net in PRIVATE):
        raise ValueError("not a bounded LAN IPv4 interface")
    return interface


def pairing_key(directory):
    """Use one stable installation key. Exclusive creation handles concurrent launches."""
    location = Path(directory) / KEY_FILE
    location.parent.mkdir(parents=True, exist_ok=True)
    if not location.exists():
        key = secrets.token_bytes(32)
        temporary = None
        try:
            with NamedTemporaryFile("wb", dir=location.parent, delete=False) as output:
                temporary = Path(output.name)
                output.write(dpapi(key) if os.name == "nt" else key)
            try:
                if os.name == "nt":
                    temporary.rename(location)
                else:
                    os.link(temporary, location)
            except FileExistsError:
                pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    raw = location.read_bytes()
    key = dpapi(raw, decrypt=True) if os.name == "nt" else raw
    if len(key) != 32:
        raise ValueError("invalid saved Kobo reconnect key")
    return key


def proof(key, message):
    return hmac.digest(key, message, "sha256").hex().encode("ascii")


class KoboLan:
    def __init__(self, key, interfaces, fixed=None, *, on_change=None, clock=monotonic):
        self.key = key
        self.interfaces = interfaces
        self.fixed = fixed
        self.on_change = on_change
        self.clock = clock
        self.lock = Lock()
        self.interface = None
        self.valid_until = 0
        self.epoch = b""
        self.seen = set()
        self.stopping = Event()
        self.threads = ()

    def refresh(self):
        try:
            eligible = tuple(interface for interface, _ in self.interfaces())
            selected = self.fixed if self.fixed in eligible else next(iter(eligible), None) if self.fixed is None else None
        except (OSError, ValueError, SubprocessError):
            selected = None
        with self.lock:
            changed = selected != self.interface or (selected is not None and self.clock() >= self.valid_until)
            if changed:
                self.interface = selected
                self.epoch = secrets.token_hex(16).encode("ascii") if selected is not None else b""
                self.seen.clear()
            self.valid_until = self.clock() + 12 if selected is not None else 0
        if changed and self.on_change is not None:
            self.on_change(str(selected.ip) if selected else None)
        return selected

    def address(self):
        with self.lock:
            return str(self.interface.ip) if self.interface and self.clock() < self.valid_until else None

    def _reader_allowed(self, address):
        if self.interface is None or self.clock() >= self.valid_until:
            return False
        try:
            return ipaddress.IPv4Address(address) in self.interface.network
        except ValueError:
            return False

    def allows(self, address):
        with self.lock:
            return self._reader_allowed(address)

    def offer(self, message, source, port):
        parts = message.split(b" ")
        if len(parts) != 3 or parts[0] != b"BOBOKOBO1" or not HEX32.fullmatch(parts[1]) or not HEX64.fullmatch(parts[2]):
            return None
        nonce = parts[1]
        if not hmac.compare_digest(parts[2], proof(self.key, b"discover " + nonce)):
            return None
        with self.lock:
            if not self._reader_allowed(source):
                return None
            address = str(self.interface.ip).encode("ascii")
            fields = b" ".join((nonce, self.epoch, address, str(port).encode("ascii")))
            return str(self.interface.ip), b"BOBOKOBO1 " + fields + b" " + proof(self.key, b"offer " + fields)

    def authorize(self, path, host, etag, header, source, port):
        try:
            fields = header.encode("ascii").split(b" ")
            if len(fields) != 3 or not HEX32.fullmatch(fields[0]) or not HEX32.fullmatch(fields[1]) or not HEX64.fullmatch(fields[2]):
                return None
            nonce, epoch, signature = fields
            message = b"request " + b"\n".join((nonce, epoch, host.encode("ascii"), etag.encode("ascii"), path.encode("ascii")))
        except (AttributeError, UnicodeEncodeError):
            return None
        with self.lock:
            if (not self._reader_allowed(source) or epoch != self.epoch or
                    host != f"{self.interface.ip}:{port}" or nonce in self.seen or
                    not hmac.compare_digest(signature, proof(self.key, message))):
                return None
            if len(self.seen) >= 4096:
                # Rotate before forgetting any accepted nonce, so old messages stay invalid.
                self.epoch = secrets.token_hex(16).encode("ascii")
                self.seen.clear()
                return None
            self.seen.add(nonce)
            return nonce

    def reply(self, nonce, status, headers, body):
        payload = b"reply " + nonce + b" " + str(status).encode("ascii") + b"\n" + headers
        return proof(self.key, payload + sha256(body).hexdigest().encode("ascii")).decode("ascii")

    def start(self, http_port):
        self.threads = (
            Thread(target=self._monitor, name="bobo-kobo-lan", daemon=True),
            Thread(target=self._listen, args=(http_port,), name="bobo-kobo-discovery", daemon=True),
        )
        for thread in self.threads:
            thread.start()

    def _monitor(self):
        while not self.stopping.is_set():
            self.refresh()
            self.stopping.wait(6)

    def _listen(self, http_port):
        listener = None
        while not self.stopping.is_set():
            if listener is None:
                try:
                    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    listener.bind(("0.0.0.0", PORT))
                    listener.settimeout(0.5)
                except OSError:
                    if listener is not None:
                        listener.close()
                        listener = None
                    self.stopping.wait(2)
                    continue
            try:
                message, peer = listener.recvfrom(160)
                result = self.offer(message, peer[0], http_port)
                if result:
                    local, response = result
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                        sender.bind((local, 0))
                        sender.sendto(response, peer)
            except socket.timeout:
                continue
            except OSError:
                listener.close()
                listener = None
        if listener is not None:
            listener.close()

    def stop(self):
        self.stopping.set()
        for thread in self.threads:
            thread.join(timeout=0.7)
