from pathlib import Path

import pytest

from app.agent import Agent
from app.data import Data
from app.store import Store
from app.tools import Tools

DATA = Path(__file__).resolve().parent.parent / "data"


class FakeLLM:
    """Plays back scripted replies and records what it was sent."""
    model = "fake"

    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def chat(self, messages, tools=None, temperature=0):
        self.sent.append((messages, tools))
        reply = self.replies.pop(0)
        return reply if isinstance(reply, dict) else {"content": reply}

    def status(self):
        return True, True


def call(name, **arguments):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


@pytest.fixture(scope="session")
def data():
    return Data(DATA)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "ops.db")


@pytest.fixture
def tools(data, store):
    return Tools(data, store)


@pytest.fixture
def agent_with(tools, store):
    return lambda *replies: Agent(FakeLLM(*replies), tools, store)
