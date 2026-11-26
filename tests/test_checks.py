"""Check behaviour, including one real HTTP round trip."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from restore_verify.checks import (
    CheckContext,
    CommandCheck,
    FileExistsCheck,
    HttpCheck,
    SqlCheck,
    build_checks,
)
from restore_verify.config import CheckSpec, DatabaseSpec
from restore_verify.models import Outcome
from restore_verify.runtime import ExecResult

from .conftest import FakeContainer

DB = DatabaseSpec(environment={"MYSQL_ROOT_PASSWORD": "x", "MYSQL_DATABASE": "app"})


def _ctx(handler) -> CheckContext:
    return CheckContext(container=FakeContainer("c", handler), db=DB)


def test_sql_check_passes_on_enough_rows():
    ctx = _ctx(lambda argv, stdin: ExecResult(0, "512\n", ""))
    result = SqlCheck("members", "SELECT COUNT(*) FROM members", min_rows=500).evaluate(ctx)
    assert result.outcome is Outcome.PASS


def test_sql_check_fails_on_too_few_rows():
    ctx = _ctx(lambda argv, stdin: ExecResult(0, "3\n", ""))
    result = SqlCheck("members", "SELECT COUNT(*) FROM members", min_rows=500).evaluate(ctx)
    assert result.outcome is Outcome.FAIL
    assert "expected at least 500" in result.detail


def test_sql_check_fails_when_query_errors():
    ctx = _ctx(lambda argv, stdin: ExecResult(1, "", "Table 'app.members' doesn't exist"))
    result = SqlCheck("members", "SELECT 1 FROM members").evaluate(ctx)
    assert result.outcome is Outcome.FAIL
    assert "doesn't exist" in result.detail


def test_command_check_reports_exit_code():
    ctx = _ctx(lambda argv, stdin: ExecResult(2, "", "nope"))
    result = CommandCheck("c", ["false"]).evaluate(ctx)
    assert result.outcome is Outcome.FAIL
    assert "exit 2" in result.detail


def test_file_check_flags_empty_file():
    ctx = _ctx(lambda argv, stdin: ExecResult(1, "", ""))
    result = FileExistsCheck("f", "/var/www/html/index.php").evaluate(ctx)
    assert result.outcome is Outcome.FAIL


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"healthy" if self.path == "/healthz" else b"nope"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def http_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_http_check_over_a_real_socket(http_server):
    ctx = _ctx(lambda argv, stdin: ExecResult(0, "", ""))
    check = HttpCheck("web", f"http://127.0.0.1:{http_server}/healthz", body_contains="healthy")
    result = check.evaluate(ctx)
    assert result.outcome is Outcome.PASS


def test_http_check_fails_on_wrong_body(http_server):
    ctx = _ctx(lambda argv, stdin: ExecResult(0, "", ""))
    check = HttpCheck("web", f"http://127.0.0.1:{http_server}/healthz", body_contains="absent")
    result = check.evaluate(ctx)
    assert result.outcome is Outcome.FAIL
    assert "body missing" in result.detail


def test_http_check_fails_when_unreachable():
    ctx = _ctx(lambda argv, stdin: ExecResult(0, "", ""))
    check = HttpCheck("web", "http://127.0.0.1:1/healthz", timeout_s=2)
    result = check.evaluate(ctx)
    assert result.outcome is Outcome.FAIL
    assert "unreachable" in result.detail


def test_build_checks_rejects_unknown_type():
    with pytest.raises(Exception, match="unknown type"):
        build_checks([CheckSpec(type="telepathy", params={})])
