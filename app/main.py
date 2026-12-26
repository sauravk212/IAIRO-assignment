"""HTTP API."""
import logging
import threading
import time
from collections import defaultdict
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from . import config
from .agent import Agent
from .data import Data
from .llm import ModelUnavailable, Ollama
from .store import Store
from .tools import Tools

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("api")


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=100)
    message: str = Field(max_length=2000)

    @field_validator("message")
    @classmethod
    def not_blank(cls, v):
        if not v.strip():
            raise ValueError("message is empty")
        return v.strip()


def _warm_up(llm):
    for _ in range(60):
        try:
            llm.warm_up()
            return log.info("model %s loaded", config.MODEL)
        except ModelUnavailable as e:
            log.warning("model not ready: %s", e)
            time.sleep(5)


def create_app(llm=None, db_path=None):
    llm = llm or Ollama()
    store = Store(db_path or config.DB_PATH)
    agent = Agent(llm, Tools(Data(config.DATA_DIR), store), store)
    locks = defaultdict(threading.Lock)  # one request at a time per session keeps turns in order

    @asynccontextmanager
    async def lifespan(_):
        if isinstance(llm, Ollama):
            threading.Thread(target=_warm_up, args=(llm,), daemon=True).start()
        yield

    app = FastAPI(title="GIFT City Ops Assistant", lifespan=lifespan)

    @app.post("/chat")
    def chat(req: ChatRequest):
        with locks[req.session_id]:
            try:
                return agent.run(req.session_id, req.message)
            except ModelUnavailable as e:
                raise HTTPException(503, f"The local model is not available. {e}")

    @app.get("/work-orders")
    def work_orders():
        return {"work_orders": store.work_orders()}

    @app.get("/health")
    def health(response: Response):
        downloaded, loaded = llm.status()
        if not loaded:
            response.status_code = 503
        return {"status": "ok" if loaded else "model_not_loaded", "model": config.MODEL,
                "model_downloaded": downloaded, "model_loaded": loaded}

    return app
