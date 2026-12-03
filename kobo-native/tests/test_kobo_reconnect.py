"""Regression tests for Kobo discovery, trust scope, and USB migration."""

from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import ipaddress
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import install_kobo
from kindle_codex_panel.kobo_reconnect import KoboLan, pairing_key, proof
from kindle_codex_panel.server import build_server


KEY = bytes(range(32))
OLD = ipaddress.IPv4Interface("192.168.50.13/24")
NEW = ipaddress.IPv4Interface("10.12.1.5/24")
CHALLENGE = b"1" * 32


@contextmanager
def running_panel(lan):
    server = build_server("127.0.0.1", 0, "4567", kobo_lan=lan)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        thread.join(3)
        server.server_close()


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.networks = [(OLD, "office")]
        self.lan = KoboLan(KEY, lambda: self.networks)
        self.lan.refresh()

    def probe(self, nonce=CHALLENGE, key=KEY):
        return b"BOBOKOBO1 " + nonce + b" " + proof(key, b"discover " + nonce)

    def request_proof(self, path, host, *, nonce=b"2" * 32, etag="", epoch=None):
        epoch = self.lan.epoch if epoch is None else epoch
        message = b"request " + b"\n".join((nonce, epoch, host.encode(), etag.encode(), path.encode()))
        return (nonce + b" " + epoch + b" " + proof(KEY, message)).decode()

    def test_scope_tracks_dynamic_network_and_fails_closed(self):
        self.assertTrue(self.lan.allows("192.168.50.21"))
        self.assertFalse(self.lan.allows("10.12.1.30"))
        self.networks[:] = [(NEW, "home")]
        self.assertEqual(self.lan.refresh(), NEW)
        self.assertFalse(self.lan.allows("192.168.50.21"))
        self.assertTrue(self.lan.allows("10.12.1.30"))
        self.networks.clear()
        self.assertIsNone(self.lan.refresh())
        self.assertIsNone(self.lan.address())
        self.assertFalse(self.lan.allows("10.12.1.30"))
        self.assertIsNone(self.lan.offer(self.probe(), "10.12.1.30", 8787))
        with running_panel(self.lan) as port:
            with patch.object(self.lan, "allows", return_value=False):
                connection = HTTPConnection("127.0.0.1", port, timeout=4)
                try:
                    connection.request("GET", "/panel/4567/kobo/language.txt")
                    self.assertEqual(connection.getresponse().read(), b"zh-TW\n")
                finally:
                    connection.close()

    def test_manual_interface_stays_pinned(self):
        lan = KoboLan(KEY, lambda: self.networks, OLD)
        self.assertEqual(lan.refresh(), OLD)
        self.networks[:] = [(NEW, "home")]
        self.assertIsNone(lan.refresh())
        self.assertFalse(lan.allows("10.12.1.30"))

    def test_stalled_network_scan_expires_scope_and_prevents_replay_on_recovery(self):
        time = [0]
        lan = KoboLan(KEY, lambda: self.networks, clock=lambda: time[0])
        lan.refresh()
        epoch = lan.epoch
        time[0] = 13
        self.assertIsNone(lan.address())
        self.assertFalse(lan.allows("192.168.50.21"))
        self.assertIsNone(lan.offer(self.probe(), "192.168.50.21", 8787))
        lan.refresh()
        self.assertNotEqual(epoch, lan.epoch)
        self.assertTrue(lan.allows("192.168.50.21"))

    def test_offer_requires_valid_pairing_and_signs_nonce_and_endpoint(self):
        self.assertIsNone(self.lan.offer(self.probe(key=b"a" * 32), "192.168.50.21", 8787))
        self.assertIsNone(self.lan.offer(self.probe(), "192.168.51.21", 8787))
        source, offer = self.lan.offer(self.probe(), "192.168.50.21", 8787)
        version, challenge, epoch, address, port, signature = offer.split()
        self.assertEqual((version, challenge, epoch, address, port),
                         (b"BOBOKOBO1", CHALLENGE, self.lan.epoch, b"192.168.50.13", b"8787"))
        self.assertEqual(source, str(OLD.ip))
        expected = proof(KEY, b"offer " + b" ".join((challenge, epoch, address, port)))
        self.assertEqual(signature, expected)
        self.assertNotEqual(signature, proof(KEY, b"offer " + b" ".join((challenge, epoch, address, b"8788"))))

    def test_native_get_cannot_replay_or_change_path_host_etag_or_network(self):
        host = f"{OLD.ip}:8787"
        path = "/_bobo/kobo/language.txt"
        header = self.request_proof(path, host)
        source = "192.168.50.21"
        self.assertIsNone(self.lan.authorize(path + "?lang=en", host, "", header, source, 8787))
        self.assertIsNone(self.lan.authorize(path, host, "changed", header, source, 8787))
        self.assertIsNone(self.lan.authorize(path, host.replace("8787", "8788"), "", header, source, 8787))
        self.assertEqual(self.lan.authorize(path, host, "", header, source, 8787), b"2" * 32)
        self.assertIsNone(self.lan.authorize(path, host, "", header, source, 8787))
        old_epoch = self.lan.epoch
        self.networks[:] = [(NEW, "home")]
        self.lan.refresh()
        host = f"{NEW.ip}:8787"
        header = self.request_proof(path, host, epoch=old_epoch)
        self.assertIsNone(self.lan.authorize(path, host, "", header, "10.12.1.30", 8787))
        header = self.request_proof(path, host)
        self.assertEqual(self.lan.authorize(path, host, "", header, "10.12.1.30", 8787), b"2" * 32)

    def test_native_http_signs_complete_head_and_body_and_limits_routes(self):
        with running_panel(self.lan) as port, patch.object(self.lan, "_reader_allowed", return_value=True):
            host = f"{OLD.ip}:{port}"

            def request(path, nonce):
                connection = HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    headers = {"Host": host, "X-Bobo-Proof": self.request_proof(path, host, nonce=nonce)}
                    connection.request("GET", path, headers=headers)
                    response = connection.getresponse()
                    raw = response.getheaders()
                    body = response.read()
                    return response.status, raw, body
                finally:
                    connection.close()

            nonce = b"3" * 32
            path = "/_bobo/kobo/language.txt"
            status, headers, body = request(path, nonce)
            self.assertEqual((status, body), (200, b"zh-TW\n"))
            self.assertEqual(headers[-1][0], "X-Bobo-Proof")
            wire = b"".join(f"{k}: {v}\r\n".encode() for k, v in headers[:-1])
            expected = proof(KEY, b"reply " + nonce + b" 200\n" + wire + sha256(body).hexdigest().encode())
            self.assertEqual(headers[-1][1].encode(), expected)
            self.assertEqual(request(path, nonce)[0], 404)
            self.assertEqual(request("/_bobo/kobo/catalog.json", b"4" * 32)[0], 404)
            self.assertEqual(request("/boboview/watchlist", b"5" * 32)[0], 404)

    def test_usb_upgrade_provisions_matching_legacy_record_only_and_preserves_pair(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            drive = root / "device"
            (drive / ".kobo").mkdir(parents=True)
            (drive / ".kobo" / "version").write_text("N873mock,x,4.38.23852")
            menu = drive / ".adds" / "nm"
            menu.mkdir(parents=True)
            (menu / "doc").touch()
            app = drive / ".adds" / "kobo-desk-pet"
            app.mkdir()
            existing = b"192.168.50.13 8787 4567\n"
            (app / "host.conf").write_bytes(existing)
            remembered = root / "saved-url.txt"
            secret = app / "reconnect.kdp"
            with patch.object(install_kobo, "PAIRING_FILE", remembered), \
                    patch.object(install_kobo, "settings_directory", return_value=root / "settings"):
                remembered.write_text("http://192.168.70.13:8787/panel/4567/kobo/", encoding="ascii")
                install_kobo.install(drive, None)
                self.assertFalse(secret.exists())
                remembered.write_text(install_kobo.browser_url(existing.decode()), encoding="ascii")
                install_kobo.install(drive, None)
                wire = secret.read_bytes()
                self.assertEqual(wire, b"BOBOKOBO1 " + pairing_key(root / "settings").hex().encode() + b"\n")
                cached = app / "reconnect-ip.kdp"
                cached.write_text("192.168.50.13\n", encoding="ascii")
                install_kobo.install(drive, None)
                self.assertEqual(secret.read_bytes(), wire)
                self.assertTrue(cached.exists())
                self.assertEqual((app / "host.conf").read_bytes(), existing)
                install_kobo.install(drive, "http://192.168.50.14:8787/panel/5678/kobo/")
                self.assertFalse(secret.exists())
                self.assertFalse(cached.exists())


if __name__ == "__main__":
    unittest.main()
