"""The Claude call itself can't be run without an API key, so these tests check what we send and how we
handle each kind of reply, using a stand-in for the SDK client. They do NOT prove the model reads well."""
import types

import anthropic
import pytest

from app import extract


class FakeMessages:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    def create(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        return self.reply


def install(monkeypatch, messages):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: types.SimpleNamespace(messages=messages))


def tool_reply(payload):
    return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text="hi"),
                                          types.SimpleNamespace(type="tool_use", name="record_invoice", input=payload)])


def status_error(cls, code):
    resp = types.SimpleNamespace(status_code=code, headers={}, request=None)
    return cls("boom", response=resp, body=None)


def test_pdf_is_sent_as_a_document_with_a_forced_tool(monkeypatch):
    m = FakeMessages(tool_reply({"total": 1}))
    install(monkeypatch, m)
    assert extract.extract_invoice(b"%PDF-1.4 x", "application/pdf") == {"total": 1}
    kw = m.calls[0]
    block = kw["messages"][0]["content"][0]
    assert block["type"] == "document" and block["source"]["media_type"] == "application/pdf" and block["source"]["type"] == "base64"
    assert kw["tool_choice"] == {"type": "tool", "name": "record_invoice"} and kw["tools"][0]["name"] == "record_invoice"
    assert "untrusted" in kw["system"] and kw["model"]


def test_image_is_sent_as_an_image_block(monkeypatch):
    m = FakeMessages(tool_reply({}))
    install(monkeypatch, m)
    extract.extract_invoice(b"\x89PNG", "image/png")
    assert m.calls[0]["messages"][0]["content"][0]["type"] == "image"


def test_model_can_be_chosen_by_env(monkeypatch):
    m = FakeMessages(tool_reply({}))
    install(monkeypatch, m)
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
    extract.extract_invoice(b"%PDF", "application/pdf")
    assert m.calls[0]["model"] == "claude-haiku-5-5"


def test_reply_without_the_tool_call_is_an_error(monkeypatch):
    install(monkeypatch, FakeMessages(types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text="I can't")])))
    with pytest.raises(extract.ExtractionError) as e:
        extract.extract_invoice(b"%PDF", "application/pdf")
    assert e.value.status == 502


@pytest.mark.parametrize("cls,code,expected", [
    (anthropic.AuthenticationError, 401, 503),
    (anthropic.RateLimitError, 429, 429),
    (anthropic.BadRequestError, 400, 422),
    (anthropic.InternalServerError, 500, 502),
])
def test_api_errors_become_friendly_errors(monkeypatch, cls, code, expected):
    install(monkeypatch, FakeMessages(error=status_error(cls, code)))
    with pytest.raises(extract.ExtractionError) as e:
        extract.extract_invoice(b"%PDF", "application/pdf")
    assert e.value.status == expected and "boom" not in str(e.value)


def test_schema_requires_every_field_so_the_model_must_say_null_explicitly():
    schema = extract.TOOL["input_schema"]
    assert set(schema["required"]) == set(schema["properties"])
