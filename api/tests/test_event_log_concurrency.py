"""Several test workers emit events for one execution at once, and the API may write to the same run from another
process (stop, human action). Event numbers are unique per run: a clash must never fail the caller."""
import threading

import mongomock

from api.services.events import EventLog, ensure_event_indexes


def _coll():
    coll = mongomock.MongoClient()["qa"]["run_events"]
    ensure_event_indexes(coll)
    return coll


def test_parallel_workers_all_events_saved():
    coll = _coll()
    log = EventLog(coll, "ex1", "default")
    errors = []

    def emit_many(k):
        try:
            for n in range(50):
                log.emit("log", message=f"{k}-{n}")
        except Exception as exc:   # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=emit_many, args=(k,)) for k in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    seqs = sorted(d["seq"] for d in coll.find({"run_id": "ex1"}))
    assert seqs == list(range(1, 251))


def test_writer_in_another_process_does_not_break_the_worker():
    coll = _coll()
    worker = EventLog(coll, "ex1", "default")
    worker.emit("log", message="first")
    api = EventLog(coll, "ex1", "default")          # opened later (stop button), knows seq 1
    api.emit("log", message="stop requested")       # takes seq 2
    assert worker.emit("log", message="next") == 3  # the worker's next number was taken: it moves on
    assert sorted(d["seq"] for d in coll.find({"run_id": "ex1"})) == [1, 2, 3]
