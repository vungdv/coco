"""The review command against a stand-in for Supabase Auth and PostgREST."""

import json
import sys
from typing import Any

import httpx2
import pytest

from evals import review
from evals.staff_orders import StaffError, StaffOrders

MESSAGE = "mai cho chị 2 phần"


def stored(source: str, op: str, change: int, at: str, message: str = "") -> dict[str, Any]:
    return {
        "source": source,
        "op": op,
        "quantity": change,
        "requested_quantity": abs(change),
        "message": message,
        "created_at": f"2026-12-{at}:00+00:00",
    }


def row(n: int = 1) -> dict[str, Any]:
    lines = [stored("zalo", "add", 5, "22T02:00", MESSAGE), stored("staff", "reduce", -3, "22T03:00")]
    return {"id": f"o{n}", "customer_name": "Mai", "delivery_date": "2026-12-23", "order_lines": lines}


class FakeSupabase:
    def __init__(self, rows: list[dict[str, Any]], most_rows: int = 1000) -> None:
        self.rows, self.most_rows = rows, most_rows
        self.restaurant: str | None = "r1"
        self.password = "right"
        self.orders_status = 200
        self.requests: list[httpx2.Request] = []

    def http(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._handle))

    def client(self) -> StaffOrders:
        return StaffOrders("http://supabase.test/", "anon", http=self.http())

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        match request.url.path:
            case "/auth/v1/token":
                right = json.loads(request.content)["password"] == self.password
                return httpx2.Response(200, json={"access_token": "jwt"}) if right else httpx2.Response(400, json={})
            case "/auth/v1/logout":
                return httpx2.Response(204)
        if request.headers["authorization"] != "Bearer jwt":
            return httpx2.Response(401)
        if request.url.path == "/rest/v1/rpc/my_restaurant_id":
            return httpx2.Response(200, content=json.dumps(self.restaurant))  # `null` for none, as PostgREST
        if self.orders_status != 200:
            return httpx2.Response(self.orders_status, json={"message": MESSAGE})
        start = int(request.url.params["offset"])
        size = min(int(request.url.params["limit"]), self.most_rows)
        return httpx2.Response(200, json=self.rows[start : start + size])

    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]


def run(monkeypatch: pytest.MonkeyPatch, supabase: FakeSupabase, *, terminal: bool = True) -> None:
    monkeypatch.setenv("SUPABASE_URL", "http://supabase.test")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    monkeypatch.setattr(sys, "argv", ["review", "--since", "2026-12-21"])
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: "chef@example.com")
    monkeypatch.setattr(review, "getpass", lambda _: "right")
    monkeypatch.setattr(review, "StaffOrders", lambda url, key: StaffOrders(url, key, http=supabase.http()))
    review.main()


def test_the_reviewer_signs_in_and_sees_the_corrected_orders(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given one corrected order, when a member of staff runs the command, then it is listed with the customer's words,
    and the sign-in is ended: protects the whole path from the order book to the reviewer."""
    supabase = FakeSupabase([row()])
    run(monkeypatch, supabase)
    shown = capsys.readouterr().out
    assert "Corrected since 2026-12-21: 1" in shown and MESSAGE in shown
    assert supabase.paths()[-1] == "/auth/v1/logout"
    assert supabase.requests[-1].url.params["scope"] == "local"


def test_no_corrected_order_is_said_plainly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given a week with no correction, when the command runs, then it says 0: protects against an empty screen that
    could also mean a failure."""
    run(monkeypatch, FakeSupabase([]))
    assert "Corrected since 2026-12-21: 0" in capsys.readouterr().out


def test_outside_a_terminal_nothing_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given output that goes to a file or a CI log, when the command runs, then it stops before it signs in: protects
    customers' messages from a log that anyone can read (Q-SEC-4, Q-SEC-10)."""
    supabase = FakeSupabase([row()])
    with pytest.raises(SystemExit, match="terminal only"):
        run(monkeypatch, supabase, terminal=False)
    assert supabase.requests == []


def test_every_page_is_read() -> None:
    """Given more orders than the project allows in one answer, when they are read, then all of them come back once:
    protects against a busy week that loses corrections without a word."""
    supabase = FakeSupabase([row(n) for n in range(5)], most_rows=2)
    with supabase.client() as orders:
        orders.sign_in("chef@example.com", "right")
        assert len(orders.changed_since(review.dt.datetime(2026, 12, 21, tzinfo=review.VN_TZ))) == 5


def test_a_wrong_password_is_said_and_nothing_is_read() -> None:
    """Given a wrong password, when the reviewer signs in, then the command says so: protects against a bare status."""
    supabase = FakeSupabase([row()])
    with supabase.client() as orders, pytest.raises(StaffError, match="email or password is wrong"):
        orders.sign_in("chef@example.com", "wrong")
    assert supabase.paths() == ["/auth/v1/token"]


def test_an_account_with_no_restaurant_is_refused() -> None:
    """Given an account that is not staff, when it signs in, then the command says so: Row Level Security answers no
    rows, which would look like a week with no mistakes."""
    supabase = FakeSupabase([])
    supabase.restaurant = None
    with supabase.client() as orders, pytest.raises(StaffError, match="not staff"):
        orders.sign_in("chef@example.com", "right")


def test_an_error_says_the_status_and_never_the_answer() -> None:
    """Given an answer that quotes a customer, when the read fails, then the error holds the status only (Q-SEC-4)."""
    supabase = FakeSupabase([row()])
    supabase.orders_status = 500
    with supabase.client() as orders, pytest.raises(StaffError) as caught:
        orders.sign_in("chef@example.com", "right")
        orders.changed_since(review.dt.datetime(2026, 12, 21, tzinfo=review.VN_TZ))
    assert str(caught.value) == "reading the orders: HTTP 500"


def test_supabase_that_does_not_answer_is_said() -> None:
    """Given no connection, when the reviewer signs in, then one line says why: protects against a stack trace."""

    def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    http = httpx2.Client(transport=httpx2.MockTransport(down))
    with StaffOrders("http://supabase.test", "anon", http=http) as orders:
        with pytest.raises(StaffError, match="does not answer: ConnectError"):
            orders.sign_in("chef@example.com", "right")
