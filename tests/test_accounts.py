"""Hesap defteri parolayı saklamaz; depo sayfaları giriş ister."""

import json
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from otonom_depo.web.accounts import AccountBook, AccountError
from otonom_depo.web.server import serve


class TestAccountBook(unittest.TestCase):
    def test_register_stores_hash_and_reopens(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "accounts.json"
            book = AccountBook(path)
            book.register("Ayse", "gizli-anahtar", "Ayşe Yılmaz")
            token = book.authenticate("ayse", "gizli-anahtar")
            raw = path.with_suffix(".db").read_bytes()
            self.assertNotIn(b"gizli-anahtar", raw)
            reopened = AccountBook(path)
            self.assertEqual(reopened.username_for(token), "ayse")
            self.assertEqual(reopened.display_name("ayse"), "Ayşe Yılmaz")
            self.assertEqual(reopened.warehouse_for(token), "WH-AYSE")
            self.assertEqual(reopened.role_for(token), "owner")

    def test_duplicate_and_bad_password(self) -> None:
        with TemporaryDirectory() as folder:
            book = AccountBook(Path(folder) / "accounts.json")
            book.register("depo", "sekizkarakter", "Depo")
            with self.assertRaises(AccountError):
                book.register("depo", "baskaparola", "Depo")
            with self.assertRaises(AccountError):
                book.authenticate("depo", "yanlisparola")
            with self.assertRaises(AccountError):
                book.register("x", "sekizkarakter", "Kısa")


class TestLoginGate(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = TemporaryDirectory()
        accounts = AccountBook(Path(self.folder.name) / "accounts.json")
        self.server = serve(host="127.0.0.1", port=0, accounts=accounts)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address[:2]
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()
        self.folder.cleanup()

    def test_pages_require_login_and_users_do_not_share_stock(self) -> None:
        self.assertEqual(self._status("GET", "/api/snapshot"), 401)
        self.assertEqual(self._status("GET", "/"), 303)
        first = self._register("ayse", "gizli-anahtar", "Ayşe")
        second = self._register("mehmet", "baska-anahtar", "Mehmet")
        self.assertNotEqual(first["cookie"], second["cookie"])
        self._stock_up(first["cookie"])
        self._stock_up(second["cookie"])

        order = self._json(
            "POST",
            "/api/orders",
            {
                "city": "Ankara",
                "district": "Çankaya",
                "line": "Atatürk Bulvarı No:10",
                "items": [{"sku": "SKU-SU", "quantity": 2}],
            },
            cookie=first["cookie"],
        )
        self.assertTrue(order["ok"])
        self.assertEqual(order["snapshot"]["warehouse_id"], "WH-AYSE")
        self.assertEqual(order["snapshot"]["owner"], "Ayşe")
        self.assertEqual(self._stock(first["cookie"], "SKU-SU"), 48)
        second_view = self._json("GET", "/api/snapshot", cookie=second["cookie"])
        self.assertEqual(second_view["snapshot"]["warehouse_id"], "WH-MEHMET")
        self.assertEqual(second_view["snapshot"]["owner"], "Mehmet")
        self.assertEqual(self._stock(second["cookie"], "SKU-SU"), 50)

        added = self._json(
            "POST",
            "/api/members",
            {"username": "mehmet", "role": "picker"},
            cookie=first["cookie"],
        )
        self.assertTrue(added["ok"])
        self._json("POST", "/api/use-warehouse", {"warehouse_id": "WH-AYSE"}, cookie=second["cookie"])
        self.assertEqual(self._stock(second["cookie"], "SKU-SU"), 48)
        denied, _, denied_body = self._open(
            "POST",
            "/api/products",
            {"sku": "YENI", "name": "Yeni mal", "weight": 0.1, "volume": 0.001, "handling": "standard"},
            second["cookie"],
        )
        self.assertEqual(denied, 403)
        self.assertIn("yetkin", denied_body["error"])

        logout = self._json("POST", "/api/logout", {}, cookie=first["cookie"])
        self.assertTrue(logout["ok"])
        self.assertEqual(self._status("GET", "/api/snapshot", cookie=first["cookie"]), 401)

    def _stock_up(self, cookie: str) -> None:
        self._json(
            "POST",
            "/api/products",
            {"sku": "SKU-SU", "name": "Pet şişe su", "weight": 0.5, "volume": 0.001, "handling": "standard"},
            cookie=cookie,
        )
        self._json(
            "POST",
            "/api/shelves",
            {"shelf_id": "A-01", "aisle": "A", "bay": 1, "max_weight_kg": 50, "max_volume_m3": 0.2},
            cookie=cookie,
        )
        self._json("POST", "/api/stock", {"sku": "SKU-SU", "shelf_id": "A-01", "quantity": 50}, cookie=cookie)

    def _register(self, username: str, password: str, display_name: str) -> dict[str, str]:
        status, headers, body = self._open(
            "POST",
            "/api/register",
            {"username": username, "password": password, "display_name": display_name},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        return {"cookie": cookie, "username": body["username"]}

    def _stock(self, cookie: str, sku: str) -> int:
        view = self._json("GET", "/api/snapshot", cookie=cookie)
        products = {item["sku"]: item for item in view["snapshot"]["products"]}
        return products[sku]["physical"]

    def _status(self, method: str, path: str, cookie: str | None = None) -> int:
        status, _, _ = self._open(method, path, None if method == "GET" else {}, cookie)
        return status

    def _json(self, method: str, path: str, payload: dict | None = None, cookie: str | None = None) -> dict:
        status, _, body = self._open(method, path, payload, cookie)
        self.assertEqual(status, 200)
        return body

    def _open(
        self,
        method: str,
        path: str,
        payload: dict | None,
        cookie: str | None = None,
    ) -> tuple[int, dict[str, str], dict]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if cookie:
            headers["Cookie"] = cookie
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        opener = urllib.request.build_opener(_NoRedirect())
        try:
            with opener.open(request, timeout=5) as response:
                raw = response.read()
                parsed = json.loads(raw) if raw else {}
                return response.status, dict(response.headers), parsed
        except urllib.error.HTTPError as error:
            raw = error.read()
            parsed = json.loads(raw) if raw else {}
            return error.code, dict(error.headers), parsed


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


if __name__ == "__main__":
    unittest.main()
