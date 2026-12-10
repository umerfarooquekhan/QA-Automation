"""Several users at once: their jobs run side by side, never share a login, and the live view of a browser
never shows the page of the test before."""
import threading
import time
from datetime import datetime, timezone

from bson import ObjectId

import api.services.live as live
import core.login
from api.worker import Worker


def _queued_execution(store, user: str) -> ObjectId:
    return store.db["executions"].insert_one({
        "status": "queued", "created_at": datetime.now(timezone.utc), "workspace_id": user,
        "run_id": str(ObjectId()), "case_uids": [], "options": {"workers": 1}}).inserted_id


def test_two_users_jobs_run_at_the_same_time(store, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKER_JOBS", "3")
    w = Worker(store=store, headless=True, data_dir=tmp_path, worker_id="multi", poll_s=0.05)
    spans: dict[str, tuple[float, float]] = {}

    def fake_execute_tests(ex):
        t0 = time.monotonic()
        time.sleep(0.6)
        spans[str(ex["_id"])] = (t0, time.monotonic())
        store.db["executions"].update_one({"_id": ex["_id"]}, {"$set": {"status": "completed"}})
        return "finished"

    monkeypatch.setattr(w, "execute_tests", fake_execute_tests)
    a, b = _queued_execution(store, "user-a"), _queued_execution(store, "user-b")
    loop = threading.Thread(target=w.run_forever, daemon=True)
    loop.start()
    deadline = time.monotonic() + 10
    while len(spans) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    w._stop.set()
    loop.join(5)
    assert set(spans) == {str(a), str(b)}
    (a0, a1), (b0, b1) = spans[str(a)], spans[str(b)]
    assert a0 < b1 and b0 < a1          # overlapping: the second user did not wait for the first


def test_each_job_keeps_its_own_login(tmp_path, monkeypatch):
    monkeypatch.setattr(core.login, "DATA_DIR", tmp_path)

    class FakeSession:
        page = type("P", (), {"url": "https://shared-site.test/home"})()

        def save_state(self, path):
            return str(path)

    one = core.login._success(FakeSession(), "https://shared-site.test/login", [], tmp_path / "exec-1.json")
    two = core.login._success(FakeSession(), "https://shared-site.test/login", [], tmp_path / "exec-2.json")
    assert one.session_file != two.session_file          # same site, different jobs: never the same file
    w = Worker.__new__(Worker)
    w.data_dir = tmp_path
    assert w._login_file("exec", "a") != w._login_file("exec", "b")


def test_new_test_in_a_slot_never_shows_the_old_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "LIVE_DIR", tmp_path)
    key = f"exec-{ObjectId()}-0"
    live.frame_path(key).write_bytes(b"old test's page")
    live.meta_path(key).write_text("{}")

    class FakePage:
        class context:
            @staticmethod
            def new_cdp_session(page):
                raise RuntimeError("no browser in this test")

    live.Screencast(FakePage(), key).start()      # the next test starts in this browser slot
    assert not live.frame_path(key).exists() and not live.meta_path(key).exists()


def test_live_view_keeps_the_last_picture_of_a_page_that_stopped_changing(tmp_path, monkeypatch):
    """Pictures are written at most 5 times a second, but the newest one always arrives in the end."""
    monkeypatch.setattr(live, "LIVE_DIR", tmp_path)
    key = f"exec-{ObjectId()}-1"
    cast = live.Screencast(None, key)
    cast.cdp = type("C", (), {"send": staticmethod(lambda *a, **k: None)})()
    import base64
    for i in range(10):                         # a burst of frames, as from an animation
        cast._on_frame({"sessionId": 1, "data": base64.b64encode(f"frame {i}".encode()).decode()})
    time.sleep(0.5)
    assert live.frame_path(key).read_bytes() == b"frame 9"
    cast._on_frame({"sessionId": 1, "data": base64.b64encode(b"final page").decode()})
    cast.stop()                                 # the test ends right away: its final page is still shown
    assert live.frame_path(key).read_bytes() == b"final page"
