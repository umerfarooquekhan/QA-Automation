"""Human help while tests run in parallel: the waiting step names the live browser of ITS slot, and only one
step is shown at a time (a second one waits, and is skipped when the first person's help already solved it)."""
import threading
import time

import mongomock
from bson import ObjectId

from api.services.events import EventLog
from api.services.gate import ApiHumanGate
from core.blockers import Blocker


class Page:
    def wait_for_timeout(self, ms):
        time.sleep(ms / 1000)


def test_one_step_at_a_time_with_the_slots_live_browser():
    db = mongomock.MongoClient().db
    eid = ObjectId()
    db.executions.insert_one({"_id": eid, "status": "running"})
    slot = threading.local()
    gate = ApiHumanGate(db.executions, str(eid), EventLog(db.events, str(eid), "default"), timeout_s=5, poll_s=0.05,
                        live_key_fn=lambda: f"exec-{eid}-{slot.value}")
    solved = threading.Event()
    seen = []

    def check():
        return None if solved.is_set() else Blocker(kind="otp", detail="code", url="https://x.test/verify")

    def watcher():
        while not solved.is_set():
            doc = db.executions.find_one({"_id": eid})
            if doc.get("human"):
                seen.append(doc["human"]["live_key"])
                time.sleep(0.2)
                solved.set()                       # the person types the code
            time.sleep(0.02)

    results = {}

    def test_in_slot(n):
        slot.value = n
        results[n] = gate.wait(Page(), check(), check)

    threading.Thread(target=watcher, daemon=True).start()
    threads = [threading.Thread(target=test_in_slot, args=(n,)) for n in (1, 2)]
    for t in threads:
        t.start()
        time.sleep(0.05)
    for t in threads:
        t.join(5)
    assert results == {1: True, 2: True}
    assert seen and set(seen) == {f"exec-{eid}-1"}       # one banner, for the slot that asked first
    assert db.executions.find_one({"_id": eid}).get("human") is None
    assert db.executions.find_one({"_id": eid}).get("human_handoffs") == 1
