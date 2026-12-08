"""Live view on Windows: a frame file that is locked for a moment must not stop the picture."""
from __future__ import annotations

import os

import api.services.live as live


def test_replace_retries_while_the_file_is_locked(tmp_path, monkeypatch):
    src, dst = tmp_path / "f.tmp", tmp_path / "f.jpg"
    src.write_bytes(b"new")
    dst.write_bytes(b"old")
    real, calls = os.replace, {"n": 0}

    def flaky(a, b):
        calls["n"] += 1
        if calls["n"] < 3:                       # Windows: the API is reading the old frame
            raise PermissionError(13, "locked")
        real(a, b)

    monkeypatch.setattr(live.os, "replace", flaky)
    live._replace(src, dst)
    assert dst.read_bytes() == b"new" and calls["n"] == 3


def test_read_frame_survives_a_locked_or_missing_file(tmp_path, monkeypatch):
    path = tmp_path / "f.jpg"
    assert live.read_frame(path) is None                  # no picture yet
    path.write_bytes(b"jpg")
    real, calls = type(path).read_bytes, {"n": 0}

    def flaky(self):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError(13, "locked")
        return real(self)

    monkeypatch.setattr(type(path), "read_bytes", flaky)
    assert live.read_frame(path) == b"jpg" and calls["n"] == 2


def test_frame_answers_304_when_the_picture_did_not_change(client, new_run, tmp_path, monkeypatch):
    monkeypatch.setattr(live, "LIVE_DIR", tmp_path)
    key = f"run-{new_run()['id']}"
    assert client.get(f"/api/live/{key}/frame.jpg").status_code == 404          # no picture yet
    live.frame_path(key).write_bytes(b"jpg-1")
    first = client.get(f"/api/live/{key}/frame.jpg")
    assert first.status_code == 200 and first.content == b"jpg-1" and first.headers["etag"]
    same = client.get(f"/api/live/{key}/frame.jpg", headers={"If-None-Match": first.headers["etag"]})
    assert same.status_code == 304 and same.content == b""
    live.frame_path(key).write_bytes(b"jpg-two")                                   # a new picture
    new = client.get(f"/api/live/{key}/frame.jpg", headers={"If-None-Match": first.headers["etag"]})
    assert new.status_code == 200 and new.content == b"jpg-two"
