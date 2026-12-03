from datetime import datetime, timezone

import pytest

from morning_brief import llm
from morning_brief.update import shares_gemini_quota


def kst(y, mo, d, h, mi=0):
    from zoneinfo import ZoneInfo
    return datetime(y, mo, d, h, mi, tzinfo=ZoneInfo("Asia/Seoul"))


def test_quota_window_winter():
    # 겨울(PST): 한도 초기화 = KST 17시
    morning = kst(2026, 12, 5, 5, 30)
    assert not shares_gemini_quota(kst(2026, 12, 4, 16), morning)   # 16시 몫은 아침 전에 초기화
    assert shares_gemini_quota(kst(2026, 12, 4, 20), morning)       # 20시는 아침과 같은 한도


def test_quota_window_summer():
    # 여름(PDT): 한도 초기화 = KST 16시 → 16시 업데이트도 아침과 같은 한도
    morning = kst(2027, 7, 2, 5, 30)
    assert shares_gemini_quota(kst(2027, 7, 1, 16, 5), morning)
    assert shares_gemini_quota(kst(2027, 7, 1, 20), morning)


class FakeResp:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}
        self.is_success = 200 <= status < 300
        self.text = ""

    def json(self):
        return self._body


def test_exhausted_model_is_skipped(monkeypatch):
    calls = []
    quota = {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "40000s"}]}}
    groq_day = {"error": {"message": "Rate limit reached for model on tokens per day (TPD) in organization org_ABC123"}}

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kw):
            calls.append(url)
            if "googleapis" in url:
                return FakeResp(429, quota)
            return FakeResp(429, groq_day, {"retry-after": "3000"})

    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setattr(llm.httpx, "Client", Client)
    monkeypatch.setattr(llm, "_pace", lambda p: None)
    monkeypatch.setattr(llm, "_exhausted", set())
    monkeypatch.setattr(llm, "gemini_main_off", False)
    monkeypatch.setattr(llm, "prefer_groq_main", False)

    with pytest.raises(llm.LLMError) as e:
        llm.generate_json("p", tier="main")
    first = len(calls)
    assert first == 4                                  # Gemini 2 + Groq 2, 각 한 번씩만
    assert "org_ABC123" not in str(e.value)            # 공개 로그에 조직 ID 노출 금지
    with pytest.raises(llm.LLMError):
        llm.generate_json("p", tier="main")
    assert len(calls) == first                         # 두 번째부터는 아무것도 부르지 않음


def test_gemini_main_off(monkeypatch):
    calls = []

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kw):
            calls.append(url)
            return FakeResp(200, {"choices": [{"message": {"content": '{"ok": 1}'}}]})

    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setattr(llm.httpx, "Client", Client)
    monkeypatch.setattr(llm, "_pace", lambda p: None)
    monkeypatch.setattr(llm, "_exhausted", set())
    monkeypatch.setattr(llm, "gemini_main_off", True)
    monkeypatch.setattr(llm, "prefer_groq_main", True)
    assert llm.generate_json("p", tier="main") == {"ok": 1}
    assert all("googleapis" not in u for u in calls)
