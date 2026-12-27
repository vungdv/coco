"""The restaurant's orders as a signed-in member of staff reads them: Supabase Auth, then the order ledger's read model
through PostgREST (docs/specs/order-ledger/2.design.md, "Contracts", 4). Row Level Security answers only the member's
restaurant. The Assistant's API key cannot do this, and must not: it never gets an order's messages or names
(ADR-0043). An error never holds an answer's body, which may quote a customer."""

import datetime as dt
from typing import Any, Self

import httpx2

from evals.corrections import CORRECTING, Line, Order

TIMEOUT_SECONDS = 10.0
PAGE = 200
# `corrections` only picks the orders: `!inner` leaves out one that has no such line. `order_lines` is all its lines.
COLUMNS = (
    "id,customer_name,delivery_date,"
    "order_lines(source,op,quantity,requested_quantity,message,created_at),"
    "corrections:order_lines!inner(id)"
)


class StaffError(Exception):
    """Why the orders cannot be read, in words for the reviewer."""


class StaffOrders:
    def __init__(self, supabase_url: str, anon_key: str, *, http: httpx2.Client | None = None) -> None:
        self._http = http or httpx2.Client(timeout=TIMEOUT_SECONDS)
        self._url = supabase_url.rstrip("/")
        self._headers = {"apikey": anon_key}

    def sign_in(self, email: str, password: str) -> None:
        r = self._send(
            "POST", "/auth/v1/token", params={"grant_type": "password"}, json={"email": email, "password": password}
        )
        if r.status_code == 400:
            raise StaffError("the email or password is wrong")
        self._headers["authorization"] = f"Bearer {_ok(r, 'sign-in')['access_token']}"
        # Without a restaurant, Row Level Security answers no rows, which would read as "nothing to review".
        if _ok(self._send("POST", "/rest/v1/rpc/my_restaurant_id", json={}), "membership") is None:
            raise StaffError("this account is not staff of a restaurant")

    def changed_since(self, since: dt.datetime) -> list[Order]:
        """Every order with a line from the board or the chef's voice stored at `since` or later, deleted ones too."""
        query = {
            "select": COLUMNS,
            "corrections.source": f"in.({','.join(sorted(CORRECTING))})",
            "corrections.created_at": f"gte.{since.isoformat()}",
            "order": "id",
            "limit": str(PAGE),
        }
        orders: list[Order] = []
        # Until an empty page, not a short one: the project may allow fewer rows in an answer than PAGE.
        while page := _ok(
            self._send("GET", "/rest/v1/orders", params=query | {"offset": str(len(orders))}), "reading the orders"
        ):
            orders += [_order(row) for row in page]
        return orders

    def close(self) -> None:
        """End this sign-in only: the reviewer stays signed in on the board."""
        try:
            if "authorization" in self._headers:
                self._send("POST", "/auth/v1/logout", params={"scope": "local"})
        except StaffError:
            pass  # the list is shown already, and the sign-in expires by itself
        finally:
            self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _send(self, method: str, path: str, **request: Any) -> httpx2.Response:
        try:
            return self._http.request(method, f"{self._url}{path}", headers=self._headers, **request)
        except httpx2.TransportError as error:
            raise StaffError(f"Supabase does not answer: {type(error).__name__}") from None


def _ok(r: httpx2.Response, what: str) -> Any:
    if r.status_code != 200:
        raise StaffError(f"{what}: HTTP {r.status_code}")
    return r.json()


def _order(row: dict[str, Any]) -> Order:
    lines = tuple(
        Line(
            source=x["source"],
            op=x["op"],
            change=x["quantity"],
            asked=x["requested_quantity"],
            message=x["message"],
            stored=dt.datetime.fromisoformat(x["created_at"]),
        )
        for x in row["order_lines"]
    )
    return Order(row["customer_name"], dt.date.fromisoformat(row["delivery_date"]), lines)
