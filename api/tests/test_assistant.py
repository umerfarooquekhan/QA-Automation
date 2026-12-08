"""The in-app assistant: tools read live data, proposals change nothing until applied, secrets never reach the model."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from api.assistant.model import Reply, ToolCall
from api.main import create_app
from api.tests.conftest import _settings
from api.tests.fake_crawler import fake_crawl
from executor.case_input import from_case_doc
from executor.models import Assertion, AssertionResult, CaseResult, RecordedStep, StepLog
from executor.store import ExecStore


class ScriptedModel:
    """Plays a fixed list of steps. A step is a function(messages) -> Reply, so it can use earlier tool results."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls: list[list[dict]] = []

    def complete(self, messages, tools):
        self.calls.append(json.loads(json.dumps(messages, default=str)))
        return self.steps.pop(0)(messages) if self.steps else Reply(content="(no more steps)")


def call(name, **args):
    return lambda _m: Reply(tool_calls=[ToolCall(id=f"c-{name}", name=name, arguments=args)])


def say(text):
    return lambda _m: Reply(content=text)


def last_tool(messages) -> dict:
    return json.loads([m for m in messages if m["role"] == "tool"][-1]["content"])


def client_with(store, model):
    c = TestClient(create_app(store=store, settings=_settings(), assistant_model=lambda: model))
    c.__enter__()
    return c


def seed_failed_execution(store, run_id: str) -> tuple[str, dict]:
    case = store.cases.find_one({"run_id": run_id, "id": "TC_SIGN_IN_001"})
    ex = ExecStore(store.db)
    eid = ex.create_execution(run_id, [str(case["_id"])])
    ex.update_execution(eid, status="completed", counts={"failed": 1}, total=1, done=1)
    ex.save_result(eid, CaseResult(
        case_uid=str(case["_id"]), case_id="TC_SIGN_IN_001", title=case["title"], expected=case["expected_result"],
        status="failed", mode="ai", reason="The page shows 'Epic sadface: Username and password do not match'.",
        actual="An error banner 'Epic sadface: Username and password do not match' appeared.",
        steps=[StepLog(step=RecordedStep(action="click", element="button 'Login'"), ok=True)],
        assertions=[AssertionResult(assertion=Assertion(type="text_visible", value="Invalid credentials"), passed=False,
                                    actual="not on the page")]))
    return eid, case


def test_explains_a_failure_and_proposes_a_fix(store, new_run):
    run = new_run()
    fake_crawl(store, run["id"])
    eid, case = seed_failed_execution(store, run["id"])
    uid = str(case["_id"])
    model = ScriptedModel([
        call("list_executions", run_id=run["id"]),
        call("get_results", execution_id=eid, status="failed"),
        call("propose_edit_expected", uid=uid, expected_result="An error 'Username and password do not match' is shown.",
             reason="The app shows different wording; the test expected 'Invalid credentials'."),
        say("It is a **test problem**: the app shows another message. Apply the card to fix the expected result."),
    ])
    c = client_with(store, model)
    assert c.get("/api/assistant/thread").json() == {"id": None, "messages": [], "available": True}

    r = c.post("/api/assistant/messages", json={"text": "TC_SIGN_IN_001 fail kyun hua?",
                                                "context": {"page": "execution", "execution_id": eid}})
    assert r.status_code == 200, r.text
    msg = r.json()
    assert "test problem" in msg["text"]
    [card] = msg["proposals"]
    assert card["kind"] == "edit_expected" and card["status"] == "pending"
    assert card["payload"]["before"] == case["expected_result"]

    # the model saw the real data, with the page context, and nothing secret
    first, last = model.calls[0], model.calls[-1]
    assert f"execution_id: {eid}" in first[0]["content"]
    results = [json.loads(m["content"]) for m in last if m["role"] == "tool"][1]
    assert results["results"][0]["reason"].startswith("The page shows 'Epic sadface")
    assert "FAIL: text 'Invalid credentials' is visible" in results["results"][0]["checks"][0]
    everything = json.dumps(model.calls)
    assert "demo123-secret" not in everything and "password_enc" not in everything

    # nothing changed until Apply
    assert "approved_expected_result" not in store.cases.find_one({"_id": case["_id"]})
    a = c.post(f"/api/assistant/proposals/{card['id']}/apply")
    assert a.status_code == 200, a.text
    assert a.json()["proposal"]["status"] == "applied"
    assert store.cases.find_one({"_id": case["_id"]})["approved_expected_result"].startswith("An error 'Username")
    assert c.post(f"/api/assistant/proposals/{card['id']}/apply").status_code == 409

    thread = c.get("/api/assistant/thread").json()
    assert [m["role"] for m in thread["messages"]] == ["user", "assistant"]
    assert thread["messages"][1]["proposals"][0]["status"] == "applied"
    c.__exit__(None, None, None)


def test_new_test_plan_change_and_run_cards(store, new_run):
    run = new_run()
    fake_crawl(store, run["id"])
    rid = run["id"]
    home = [str(d["_id"]) for d in store.cases.find({"run_id": rid, "page_url": {"$regex": "8800/$"}})]
    model = ScriptedModel([
        call("propose_new_test", run_id=rid, title="Login with an empty password", type="validation",
             page_url="http://127.0.0.1:8800/login.html",
             steps=[{"action": "fill", "target_label": "the 'Username' field", "value": "{{USERNAME}}"},
                    {"action": "click", "target_label": "the 'Login' button"}],
             expected_result="An error says the password is required."),
        call("propose_plan_change", run_id=rid, uids=home, include=False, reason="Home page tests are not needed."),
        call("propose_run", run_id=rid),
        say("Three cards are ready."),
    ])
    c = client_with(store, model)
    msg = c.post("/api/assistant/messages", json={"text": "add a test, drop home tests, then run"}).json()
    new, plan, run_card = msg["proposals"]
    assert (new["kind"], plan["kind"], run_card["kind"]) == ("new_test", "plan_change", "run")
    assert store.cases.count_documents({"run_id": rid, "id": {"$regex": "^TC_CHAT"}}) == 0

    a = c.post(f"/api/assistant/proposals/{new['id']}/apply").json()
    added = store.cases.find_one({"id": "TC_CHAT_001", "run_id": rid})
    assert a["case_uid"] == str(added["_id"]) and added["needs_review"] and added["created_by"] == "assistant"
    assert added["page_key"] and added["review_status"] == "pending"
    ec = from_case_doc(added)                     # the executor can run it
    assert "Click the 'Login' button" in ec.how and ec.expected.startswith("An error says")

    c.post(f"/api/assistant/proposals/{plan['id']}/apply")
    assert all(store.cases.find_one({"_id": d["_id"]})["review_status"] == "rejected"
               for d in store.cases.find({"run_id": rid, "page_url": {"$regex": "8800/$"}}))

    r = c.post(f"/api/assistant/proposals/{run_card['id']}/apply").json()
    total = store.cases.count_documents({"run_id": rid}) - len(home)
    assert r["open_run_dialog"] == {"run_id": rid, "scope": "plan", "case_uids": [], "count": total}   # counted now
    c.__exit__(None, None, None)


def test_bad_arguments_go_back_to_the_model_and_dismiss(store, new_run):
    run = new_run()
    fake_crawl(store, run["id"])
    seen = {}

    def check_error(messages):
        seen["error"] = last_tool(messages)["error"]
        return Reply(tool_calls=[ToolCall(id="x", name="list_tests", arguments={"run_id": run["id"], "show": "guessed"})])

    def check_list(messages):
        seen["list"] = last_tool(messages)
        uid = seen["list"]["tests"][0]["uid"]
        return Reply(tool_calls=[ToolCall(id="y", name="propose_plan_change",
                                          arguments={"run_id": run["id"], "uids": [uid], "include": False, "reason": "x"})])

    model = ScriptedModel([call("get_test", uid="TC_LOGIN_001"), check_error, check_list, say("ok")])
    c = client_with(store, model)
    msg = c.post("/api/assistant/messages", json={"text": "remove a guessed test"}).json()
    assert "use list_tests" in seen["error"]
    assert seen["list"]["counts"]["guessed"] == len(seen["list"]["tests"]) > 0
    assert all(t["guessed_result"] for t in seen["list"]["tests"])
    card = msg["proposals"][0]
    d = c.post(f"/api/assistant/proposals/{card['id']}/dismiss")
    assert d.json()["status"] == "dismissed"
    assert store.cases.count_documents({"run_id": run["id"], "review_status": "rejected"}) == 0
    assert c.post(f"/api/assistant/proposals/{card['id']}/apply").status_code == 409

    # a second message in the same chat sends the history (with the card's status) back to the model
    model.steps = [say("second answer")]
    c.post("/api/assistant/messages", json={"text": "and now?"})
    history = model.calls[-1]
    assert history[1]["content"] == "remove a guessed test" and "dismissed" in history[2]["content"]
    assert c.post("/api/assistant/thread").status_code == 201
    assert c.get("/api/assistant/thread").json()["messages"] == []
    c.__exit__(None, None, None)


def test_without_an_llm_key_the_assistant_says_so(client, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    assert client.get("/api/assistant/thread").json()["available"] is False
    r = client.post("/api/assistant/messages", json={"text": "hi"})
    assert r.status_code == 503 and "DEEPSEEK_API_KEY" in r.json()["detail"]
    assert client.post("/api/assistant/messages", json={"text": ""}).status_code == 422
