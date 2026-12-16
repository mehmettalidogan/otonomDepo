"""Standart kütüphane HTTP sunucusu. Arayüz dosyalarını ve JSON uçlarını sunar."""

from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from typing import Any
from urllib.parse import urlparse

from otonom_depo.web.accounts import AccountBook, AccountError
from otonom_depo.web.console import ConsoleResult, WarehouseConsole

_STATIC = Path(__file__).resolve().parent / "static"
_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/stok": ("stok.html", "text/html; charset=utf-8"),
    "/kabul": ("kabul.html", "text/html; charset=utf-8"),
    "/siparis": ("siparis.html", "text/html; charset=utf-8"),
    "/siparisler": ("siparisler.html", "text/html; charset=utf-8"),
    "/gunluk": ("gunluk.html", "text/html; charset=utf-8"),
    "/cikis": ("cikis.html", "text/html; charset=utf-8"),
    "/giris": ("giris.html", "text/html; charset=utf-8"),
    "/kayit": ("kayit.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
_PUBLIC_PAGES = {"/giris", "/kayit", "/app.css", "/app.js"}
_MAX_BODY = 64 * 1024
_COOKIE = "session"
_ACCESS = {
    "/api/products": {"owner", "supervisor"},
    "/api/shelves": {"owner", "supervisor"},
    "/api/stock": {"owner", "supervisor"},
    "/api/orders": {"owner", "supervisor"},
    "/api/stage": {"owner", "supervisor"},
    "/api/confirm": {"owner", "supervisor", "picker"},
    "/api/dispatch": {"owner", "supervisor", "packer"},
    "/api/cancel": {"owner", "supervisor"},
    "/api/strategies": {"owner", "supervisor"},
    "/api/reset": {"owner"},
    "/api/demo": {"owner"},
    "/api/receive": {"owner", "supervisor"},
    "/api/inspect": {"owner", "supervisor"},
    "/api/count": {"owner", "supervisor"},
    "/api/return": {"owner", "supervisor"},
}


def serve(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    console: WarehouseConsole | None = None,
    accounts: AccountBook | None = None,
) -> ThreadingHTTPServer:
    """Arayüzü verilen adreste açar. `port=0` test için boş bir port seçer.

    `console` verilirse tek depo oturumu açılır ve giriş istenmez.
    Verilmezse hesap defteri devreye girer; sayfalar giriş ister.
    """

    if console is None and accounts is None:
        accounts = AccountBook(Path.cwd() / "data" / "accounts.json")
    lock = threading.Lock()
    consoles: dict[str, WarehouseConsole] = {}
    handler = _handler(console, accounts, consoles, lock)
    return ThreadingHTTPServer((host, port), handler)


def _handler(
    console: WarehouseConsole | None,
    accounts: AccountBook | None,
    consoles: dict[str, WarehouseConsole],
    lock: threading.Lock,
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/api/me":
                self._me()
                return
            if path == "/api/snapshot":
                active = self._active_console(api=True)
                if active is None:
                    return
                with lock:
                    snapshot = active.snapshot()
                self._send_json(200, {"ok": True, "snapshot": self._annotate(snapshot)})
                return
            if path in _FILES and path not in _PUBLIC_PAGES and not self._allowed():
                self._redirect("/giris")
                return
            static = _FILES.get(path)
            if static is None:
                self._send_json(404, {"ok": False, "error": "sayfa yok"})
                return
            name, content_type = static
            body = (_STATIC / name).read_bytes()
            self._send(200, content_type, body)

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                payload = self._read_json()
            except ValueError as error:
                self._send_json(400, {"ok": False, "error": str(error)})
                return
            if path in {"/api/register", "/api/login", "/api/logout", "/api/members", "/api/use-warehouse"}:
                self._account_post(path, payload)
                return
            if accounts is not None and not self._permitted(path):
                return
            active = self._active_console(api=True)
            if active is None:
                return
            try:
                with lock:
                    if accounts is not None:
                        active.set_actor(accounts.username_for(self._token()) or "")
                    result = _dispatch(active, path, payload)
                    body = _result_body(result, self._annotate(active.snapshot()))
            except ValueError as error:
                with lock:
                    snapshot = active.snapshot()
                self._send_json(400, {"ok": False, "error": str(error), "snapshot": self._annotate(snapshot)})
                return
            except Exception as error:
                with lock:
                    snapshot = active.snapshot()
                self._send_json(500, {"ok": False, "error": str(error), "snapshot": self._annotate(snapshot)})
                return
            self._send_json(200, body)

        def _account_post(self, path: str, payload: dict[str, Any]) -> None:
            if accounts is None:
                self._send_json(404, {"ok": False, "error": "hesap kapısı kapalı"})
                return
            try:
                with lock:
                    if path == "/api/members":
                        members = accounts.add_member(
                            self._token() or "",
                            str(payload.get("username", "")),
                            str(payload.get("role", "")),
                        )
                        self._send_json(200, {"ok": True, "members": members})
                        return
                    if path == "/api/use-warehouse":
                        role = accounts.use_warehouse(self._token() or "", str(payload.get("warehouse_id", "")))
                        self._send_json(200, {"ok": True, "role": role})
                        return
                    if path == "/api/logout":
                        accounts.logout(self._token() or "")
                        self._send_json(200, {"ok": True, "message": "çıkış yapıldı"}, clear_cookie=True)
                        return
                    if path == "/api/register":
                        username = accounts.register(
                            str(payload.get("username", "")),
                            str(payload.get("password", "")),
                            str(payload.get("display_name", "")),
                        )
                        token = accounts.authenticate(username, str(payload.get("password", "")))
                        name = accounts.display_name(username)
                    else:
                        token = accounts.authenticate(
                            str(payload.get("username", "")),
                            str(payload.get("password", "")),
                        )
                        username = accounts.username_for(token) or ""
                        name = accounts.display_name(username)
            except AccountError as error:
                self._send_json(400, {"ok": False, "error": str(error)})
                return
            self._send_json(
                200,
                {"ok": True, "username": username, "display_name": name},
                token=token,
            )

        def _me(self) -> None:
            if accounts is None:
                self._send_json(404, {"ok": False, "error": "hesap kapısı kapalı"})
                return
            with lock:
                username = accounts.username_for(self._token())
                if username is None:
                    self._send_json(401, {"ok": False, "error": "giriş gerekli"})
                    return
                name = accounts.display_name(username)
                token = self._token()
                role = accounts.role_for(token)
                warehouse_id = accounts.warehouse_for(token)
            self._send_json(
                200,
                {
                    "ok": True,
                    "username": username,
                    "display_name": name,
                    "role": role,
                    "warehouse_id": warehouse_id,
                    "warehouses": accounts.memberships(username),
                },
            )

        def _allowed(self) -> bool:
            if accounts is None:
                return True
            with lock:
                return accounts.username_for(self._token()) is not None

        def _active_console(self, *, api: bool) -> WarehouseConsole | None:
            if accounts is None:
                return console
            with lock:
                username = accounts.username_for(self._token())
                if username is None:
                    if api:
                        self._send_json(401, {"ok": False, "error": "giriş gerekli"})
                    else:
                        self._redirect("/giris")
                    return None
                warehouse_id = accounts.warehouse_for(self._token())
                if warehouse_id is None:
                    if api:
                        self._send_json(401, {"ok": False, "error": "giriş gerekli"})
                    else:
                        self._redirect("/giris")
                    return None
                if warehouse_id not in consoles:
                    consoles[warehouse_id] = WarehouseConsole(
                        owner=accounts.warehouse_name(warehouse_id),
                        warehouse_id=warehouse_id,
                        depot=accounts.depot(warehouse_id),
                    )
                return consoles[warehouse_id]

        def _permitted(self, path: str) -> bool:
            role = accounts.role_for(self._token()) if accounts is not None else None
            if role is None:
                self._send_json(401, {"ok": False, "error": "giriş gerekli"})
                return False
            allowed = _ACCESS.get(path)
            if allowed is not None and role not in allowed:
                self._send_json(403, {"ok": False, "error": "bu işlem için yetkin yok"})
                return False
            return True

        def _annotate(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            if accounts is None:
                return snapshot
            token = self._token()
            username = accounts.username_for(token)
            warehouse_id = accounts.warehouse_for(token)
            role = accounts.role_for(token)
            view = dict(snapshot)
            view["role"] = role
            view["warehouses"] = accounts.memberships(username) if username else []
            view["members"] = accounts.members_of(warehouse_id) if role == "owner" and warehouse_id else []
            return view

        def _token(self) -> str | None:
            raw = self.headers.get("Cookie", "")
            for part in raw.split(";"):
                name, _, value = part.strip().partition("=")
                if name == _COOKIE and value:
                    return value
            return None

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length < 0 or length > _MAX_BODY:
                raise ValueError("istek gövdesi çok büyük")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ValueError("geçersiz JSON") from error
            if not isinstance(parsed, dict):
                raise ValueError("gövde nesne olmalı")
            return parsed

        def _redirect(self, location: str) -> None:
            self.send_response(303)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            *,
            token: str | None = None,
            clear_cookie: bool = False,
        ) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if token is not None:
                self.send_header("Set-Cookie", f"{_COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=1209600")
            if clear_cookie:
                self.send_header("Set-Cookie", f"{_COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
            self.end_headers()
            self.wfile.write(body)

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def _dispatch(console: WarehouseConsole, path: str, payload: dict[str, Any]) -> ConsoleResult:
    routes: dict[str, Callable[[], ConsoleResult]] = {
        "/api/orders": lambda: console.place_order(payload),
        "/api/products": lambda: console.add_product(payload),
        "/api/shelves": lambda: console.add_shelf(payload),
        "/api/stock": lambda: console.put_stock(payload),
        "/api/receive": lambda: console.receive_goods(payload),
        "/api/inspect": lambda: console.inspect_receipt(payload),
        "/api/count": lambda: console.count_stock(payload),
        "/api/return": lambda: console.return_order(payload),
        "/api/stage": lambda: console.stage_order(payload),
        "/api/confirm": lambda: console.confirm_shelf(payload),
        "/api/dispatch": lambda: console.dispatch_order(str(payload.get("order_id", ""))),
        "/api/cancel": lambda: console.cancel_order(str(payload.get("order_id", ""))),
        "/api/strategies": lambda: console.set_strategies(payload),
        "/api/reset": lambda: console.reset(),
        "/api/demo": lambda: console.run_demo(),
    }
    action = routes.get(path)
    if action is None:
        raise ValueError("bilinmeyen işlem")
    return action()


def _result_body(result: ConsoleResult, snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": result.ok,
        "message": result.message,
        "events": [
            {
                "type": event.event_type.value,
                "at": event.occurred_at.isoformat(),
                "order_id": event.order_id,
                "message": event.message,
            }
            for event in result.events
        ],
        "snapshot": snapshot,
    }
