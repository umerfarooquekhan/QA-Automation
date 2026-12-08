"""DeepSeek sometimes writes its tool calls into the reply text (DSML markup) instead of the tool_calls field.
They must run as tool calls, and the markup must never be shown in the chat."""
from types import SimpleNamespace

from api.assistant.model import UNREADABLE, OpenAIChatModel, text_tool_calls

B = "｜"


def dsml(bars: str = B + B) -> str:
    t = lambda x: f"<{bars}DSML{bars} {x}>"
    c = lambda x: f"</{bars}DSML{bars} {x}>"
    return (f'{t("calls")} {t("invoke name=\"list_tests\"")} {t("parameter name=\"run_id\" string=\"true\"")}6b16{c("parameter")} '
            f'{t("parameter name=\"limit\" string=\"false\"")}60{c("parameter")} {c("invoke")} '
            f'{t("invoke name=\"list_tests\"")} {t("parameter name=\"query\" string=\"true\"")}TC_APPLY{c("parameter")} {c("invoke")} {c("calls")}')


def test_markup_becomes_tool_calls():
    for bars in (B, B + B, "|"):
        rest, calls = text_tool_calls(dsml(bars))
        assert rest == ""
        assert [(c.name, c.arguments) for c in calls] == [("list_tests", {"run_id": "6b16", "limit": 60}),
                                                          ("list_tests", {"query": "TC_APPLY"})]
    assert text_tool_calls("A normal answer.") == ("A normal answer.", [])


def _model(content, tool_calls=None):
    m = OpenAIChatModel.__new__(OpenAIChatModel)
    m.model = "x"
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    m._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=msg)]))))
    return m


def test_model_reply_runs_text_calls_and_never_shows_markup():
    r = _model(dsml()).complete([], [{"type": "function"}])
    assert len(r.tool_calls) == 2 and r.content == "" and len({c.id for c in r.tool_calls}) == 2
    r2 = _model(dsml()).complete([], [])          # last round: no tools may be called
    assert r2.tool_calls == [] and r2.content == UNREADABLE
