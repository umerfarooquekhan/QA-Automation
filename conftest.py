"""Test setup for the whole project: the tests run against local sites (127.0.0.1), which the SSRF guard of
core/netguard.py refuses in the real service. Tests that check the guard itself switch it back on."""
import os

os.environ.setdefault("ALLOW_PRIVATE_TARGETS", "1")
