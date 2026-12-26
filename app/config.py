"""Settings, all overridable by environment variable."""
import os
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DB_PATH = os.getenv("DB_PATH", "state/ops.db")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
MODEL = os.getenv("MODEL", "qwen3:4b-instruct-2507-q4_K_M")
NUM_CTX = int(os.getenv("NUM_CTX", "8192"))
MAX_OUTPUT_TOKENS = int(os.getenv("MAX_OUTPUT_TOKENS", "512"))
MAX_STEPS = int(os.getenv("MAX_STEPS", "6"))  # model calls per /chat request
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "600"))  # CPU inference is slow
