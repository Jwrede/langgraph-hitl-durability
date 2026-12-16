"""Small OData V4 client for the CAP order desk (stdlib only)."""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("LGHD_ODATA_URL", "http://127.0.0.1:14104")


class ODataError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


def _auth(user: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{user}".encode()).decode()


def request(method: str, path: str, body: dict | None = None, user: str = "agent", headers: dict | None = None,
            timeout: float = 20) -> tuple[int, dict, dict]:
    data = json.dumps(body).encode() if body is not None else None
    h = {"Authorization": _auth(user), "Accept": "application/json"}
    if data is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else {}), dict(r.headers)
    except urllib.error.HTTPError as e:
        raise ODataError(e.code, e.read().decode()) from None


def get(path: str, user: str = "agent") -> dict:
    return request("GET", path, user=user)[1]


def q(s: str) -> str:
    return urllib.parse.quote(s.replace("'", "''"), safe="")


# --- reads used by the agent ---------------------------------------------------------------------

def lookup_sender(email: str) -> dict | None:
    rows = get(f"/odata/v4/desk/Contacts?$filter=email%20eq%20'{q(email)}'&$expand=customer")["value"]
    return rows[0]["customer"] if rows else None


def products() -> list[dict]:
    rows = get("/odata/v4/desk/Products?$orderby=ID")["value"]
    return [{"ID": p["ID"], "name": p["name"], "unit": p["unit"], "listPrice": float(p["listPrice"])} for p in rows]


# --- writes ----------------------------------------------------------------------------------------

def create(entity: str, body: dict, key: str | None = None) -> tuple[dict, bool]:
    """POST to an entity set; with key, sends Idempotency-Key. Returns (row, replayed)."""
    headers = {"Idempotency-Key": key} if key else {}
    _, row, h = request("POST", f"/odata/v4/desk/{entity}", body, headers=headers)
    return row, h.get("Idempotent-Replayed") == "true"


# --- admin (measurement harness) -------------------------------------------------------------------

def reset() -> None:
    request("POST", "/odata/v4/admin/reset", {}, user="admin")


def all_orders() -> list[dict]:
    return get("/odata/v4/admin/Orders?$expand=items&$orderby=ID", user="admin")["value"]


def all_messages() -> list[dict]:
    return get("/odata/v4/admin/Messages?$orderby=createdAt", user="admin")["value"]


def wait_ready(timeout: float = 60) -> None:
    t0 = time.monotonic()
    while True:
        try:
            get("/odata/v4/desk/Products?$top=1")
            return
        except Exception:
            if time.monotonic() - t0 > timeout:
                raise
            time.sleep(0.3)
