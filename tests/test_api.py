import httpx
from fastapi.testclient import TestClient

from app import config
from app.llm import ModelUnavailable, Ollama
from app.main import create_app
from tests.conftest import DATA, FakeLLM, call

ASK = {"session_id": "s", "message": "Raise a work order for the chilled water fault at GIFT-D1"}


def client(monkeypatch, tmp_path, llm):
    monkeypatch.setattr(config, "DATA_DIR", DATA)
    return TestClient(create_app(llm, tmp_path / "ops.db"))


def test_chat_creates_order_that_survives_restart(monkeypatch, tmp_path):
    llm = FakeLLM(call("create_work_order", building="GIFT-D1", issue="chilled_water"), "Work order WO-0001 is raised.")
    r = client(monkeypatch, tmp_path, llm).post("/chat", json=ASK)
    assert r.status_code == 200 and r.json()["tool_calls"][0]["arguments"]["building"] == "GIFT-D1"
    restarted = client(monkeypatch, tmp_path, FakeLLM())
    [order] = restarted.get("/work-orders").json()["work_orders"]
    assert order["work_order_id"] == "WO-0001" and order["priority"] == "P1"


def test_health(monkeypatch, tmp_path):
    llm = FakeLLM()
    c = client(monkeypatch, tmp_path, llm)
    assert c.get("/health").json()["model_loaded"] is True
    llm.status = lambda: (True, False)
    r = c.get("/health")
    assert r.status_code == 503 and r.json()["model_downloaded"] is True


def test_bad_requests_and_model_down(monkeypatch, tmp_path):
    class Down(FakeLLM):
        def chat(self, *_):
            raise ModelUnavailable("connection refused")
    c = client(monkeypatch, tmp_path, Down())
    assert c.post("/chat", json={"session_id": "s", "message": "  "}).status_code == 422
    assert c.post("/chat", json={"message": "hi"}).status_code == 422
    assert c.post("/chat", json=ASK).status_code == 503


def test_ollama_request_shape(monkeypatch):
    sent = {}

    def post(url, json, timeout):
        sent.update(json, url=url)
        return httpx.Response(200, json={"message": {"content": "hi"}}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", post)
    assert Ollama("http://x", "m").chat([{"role": "user", "content": "q"}], [])["content"] == "hi"
    assert sent["url"] == "http://x/api/chat" and sent["options"]["num_ctx"] == config.NUM_CTX
    assert "tools" not in sent
