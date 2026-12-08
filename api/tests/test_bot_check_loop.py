"""A bot check that keeps restarting (the site refuses automated browsers, whoever clicks) is recognised within
a few reloads instead of waiting the full 10 minutes, the reason is said plainly, and the same site never asks
a person again. A real check that passes after one reload still works."""
from __future__ import annotations

import http.server
import socketserver
import threading

import mongomock
import pytest
from bson import ObjectId
from playwright.sync_api import sync_playwright

from api.services.events import EventLog
from api.services.gate import ApiHumanGate
from core.blockers import detect_blocker
from core.human_gate import BLOCKS_AUTOMATION, site_blocks_automation

CHALLENGE = b"""<html><head><title>Just a moment...</title></head><body><h1>Performing security verification</h1>
<p>This website uses a security service to protect against malicious bots.</p>
<script>setTimeout(() => location.reload(), %d)</script></body></html>"""
REAL = b"<html><head><title>Admin</title></head><body><h1>Admin login</h1><input name=u><input type=password></body></html>"


class _Handler(http.server.BaseHTTPRequestHandler):
    hits = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        n = _Handler.hits[self.path] = _Handler.hits.get(self.path, 0) + 1
        body = CHALLENGE % 300
        if self.path == "/passes" and n >= 2:          # a check the browser gets through after one round
            body = REAL
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def site():
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    try:
        pw = sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")
    yield b
    b.close()
    pw.stop()


def _gate():
    db = mongomock.MongoClient().db
    rid = ObjectId()
    db.runs.insert_one({"_id": rid, "status": "running"})
    return ApiHumanGate(db.runs, str(rid), EventLog(db.events, str(rid), "default"), timeout_s=60, poll_s=0.05), db, rid


def test_a_check_that_keeps_restarting_is_given_up_quickly(browser, site):
    page = browser.new_page()
    page.goto(site + "/loops")
    blocker = detect_blocker(page)
    assert blocker and blocker.kind == "cloudflare"
    gate, db, rid = _gate()
    ok = gate.wait(page, blocker, lambda: detect_blocker(page))
    assert ok is False and site_blocks_automation(gate)
    logs = [e["data"].get("message") for e in db.events.find({"type": "log"})]
    assert BLOCKS_AUTOMATION in logs
    resolved = db.events.find_one({"type": "human_resolved"})
    assert resolved["data"]["result"] == "blocked_by_site"
    assert db.runs.find_one({"_id": rid}).get("human") is None
    # the same site again: no banner, no waiting
    before = db.events.count_documents({"type": "human_needed"})
    assert gate.wait(page, detect_blocker(page), lambda: detect_blocker(page)) is False
    assert db.events.count_documents({"type": "human_needed"}) == before
    page.close()


def test_a_check_that_passes_after_one_round_still_works(browser, site):
    page = browser.new_page()
    page.goto(site + "/passes")
    gate, db, _ = _gate()
    assert gate.wait(page, detect_blocker(page), lambda: detect_blocker(page)) is True
    assert gate.last_result == "done" and not site_blocks_automation(gate)
    page.close()
