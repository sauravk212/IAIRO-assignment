# GIFT City Ops Assistant

Ask about four buildings in plain English. A local 4B-class model picks the tools, code computes the
numbers, and every answer is checked against the tool results before it is returned.

## Run it

Needs Docker with Compose v2, about 6 GB of disk, and 16 GB RAM. No GPU.

```bash
docker compose up --build -d          # first run downloads the model, about 2.5 GB
docker compose logs -f model-pull     # optional: watch the download
curl http://localhost:8000/health     # ready when "model_loaded": true

curl -X POST http://localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"session_id":"demo","message":"Was anything wrong with the chilled water at the data centre this week?"}'
curl http://localhost:8000/work-orders
```

| Task | Command |
|---|---|
| Tests (model is mocked) | `docker compose run --rm --no-deps api python -m pytest -q` |
| Regenerate `transcript.md` | `python3 scripts/transcript.py` |
| Chat in a terminal | `python3 scripts/chat.py` |
| Show that work orders survive a restart | `docker compose restart api`, then `GET /work-orders` |
| Clear work orders and sessions, keep the model | `docker compose down && docker volume rm gift-ops_state` |

`PORT`, `MODEL` and `OLLAMA_VERSION` can be set in the environment. Interactive API docs are at `/docs`.

## Architecture

```
POST /chat -> agent loop <-> Ollama (local model)
                 |
                 +-> tools -> readings, buildings and SOPs (read-only, in memory)
                 |         -> SQLite on a volume (work orders, conversation turns)
                 +-> answer checks -> response
```

| File | Role |
|---|---|
| `app/agent.py` | The loop, system prompt, and fallback |
| `app/tools.py` | Six tools: argument models, schemas, results |
| `app/rules.py` | The four SOP triggers as code |
| `app/guards.py` | Work-order intent, number and claim checks |
| `app/context.py` | Fits the conversation into the window |
| `app/llm.py` | Ollama client and recovery of malformed tool calls |
| `app/data.py`, `app/store.py`, `app/main.py` | Data loading, SQLite, HTTP |

I ran the transcript and demo in a 4-core, 16 GB GitHub Codespace (CPU only) because my connection could not download the
model. The same `docker compose up` command runs on a laptop.

No agent framework: the loop is under 100 lines, and owning it makes each failure path visible.

### The loop

1. Send the system prompt, fitted history, message and tool schemas to the model.
2. If it returns tool calls, validate and run them, append the results, and repeat.
3. If it returns text, check it. Return it if it passes, or send it back once with the reason if not.
4. Stop after 6 model calls. The last call offers no tools, so it must be an answer.
5. If there is still no valid answer, return the tools' own one-line summaries word for word. The response
   then has `"answer_from_model": false`.

| Small-model failure | Handling |
|---|---|
| Malformed call, or a call written as text | Parsed if recoverable, otherwise one message asking for it again |
| Unknown tool | Error naming the closest match and all tools |
| Wrong arguments | Validated by pydantic; the error lists the allowed arguments |
| Same call repeated | Not run again; the next step has no tools |
| Answers without the tool it needed | One reminder. If it still will not read the SOP, the agent fetches it, marked `"started_by": "agent"` |
| Invented number or ID | Sent back once, then replaced by the tool summaries |
| Repeats a rejected answer | The draft is not shown back to it, and the retry runs at temperature 0.4 |
| Says it created, deleted or notified when it did not | Same |

### Tools

`lookup_building`, `query_readings`, `find_problems`, `search_sops`, `create_work_order`, `list_work_orders`.

- **`query_readings`** returns statistics, not rows. Hourly values appear only for periods of six hours or less.
- **`find_problems`** applies the SOP thresholds in code. A 4B model cannot reliably scan 168 values for "2 or
  more consecutive hours". A test fails if the thresholds stop matching the SOP text.
- **`search_sops`** is keyword scoring. Four short documents do not justify an embedding model and its memory.
- **`create_work_order`** takes a building and an issue. Priority, team and evidence come from the SOP rule and
  the data, not the model. The same event never gets two orders.
- Building names match exactly. Fuzzy matching could turn GIFT-X9 into a real building.

### Work orders only on request

The prompt says so, but code enforces it: `create_work_order` is refused unless the current message asks for one,
or says yes to the assistant's own offer. "Should we raise one?" does not count. The building must also have come
up in the session. No delete or edit tool exists, so no prompt can remove a work order.

## Model choice

`qwen3:4b-instruct-2507-q4_K_M`, served by Ollama.

- Trained for tool calling, and Ollama returns its calls as structured JSON.
- It is the non-thinking version. Long reasoning is too slow on a laptop CPU.
- The 4-bit file is 2.5 GB, which leaves room in 16 GB RAM for an 8K context.
- Apache 2.0 licence.

It is sold as a 4B model, but its exact count is 4.02B. If the limit is meant strictly, run
`MODEL=granite4:3b docker compose up --build -d` for a smaller model.

Ollama was chosen over llama.cpp for its built-in model download and tool-call parsing, and over vLLM because
vLLM is aimed at GPUs.

## Context strategy

The window is 8,192 tokens. 512 are reserved for the answer and about 1,000 for tool schemas.

1. The latest two turns are kept in full, including tool results.
2. Older turns keep the question, the answer and a one-line summary per tool call.
3. If that is still too long, the two full turns are shortened too, then the oldest turns are dropped. A short
   note keeps their questions and any work orders.
4. Within one request, the oldest tool results are shortened last.

Tokens are estimated at 3 characters each, which overestimates English, because Ollama cuts an oversized prompt
without an error. There is no model-written summary: it would cost another slow call and could introduce errors.
The full history stays in SQLite, so the number check still sees everything.

## What the data shows, and one judgement call

SOP-W01 exempts only residential buildings from the night-flow rule. Read literally, Data Centre 1 breaches it
**every night**, at a steady 1.4 to 1.8 kl/h that matches its daytime flow. That looks like normal use rather than
a leak. The tool reports it once, with that caveat, and tells the operator to confirm with the facility manager.
I did not add an exemption that the SOP does not contain. The SOP owner should decide.

## Known limitations

- The number check confirms that a value appears in a tool result, not that it is attached to the right label.
  Small whole numbers can match by coincidence, and numbers written as words are not checked.
- A wrong claim without a number, such as "nothing was wrong", is not caught once a tool has been called.
- Work-order intent uses English patterns. Unusual phrasing gets a request to confirm.
- "Today" is fixed at 13 December 2026, the last day of data.
- Readings below the 6.0 °C normal range are not flagged, because the SOP gives no action for them.
- It cannot notify anyone. It tells the operator who to contact.
- There is no authentication, and one model instance handles one request at a time.

## With another day

1. An evaluation set of about 50 phrasings, scored on tool choice, arguments and answer, run on two or three models.
2. Check number and label together, for example building, metric and value.
3. Stream the answer, since CPU replies are slow.
4. Work-order status changes, with an audit trail and user identity.

## How AI tools were used

Claude (Anthropic) wrote the first version of the code, tests and this README from the brief and the starter kit.
It tested the service against a scripted stand-in for the model. I then ran it with the real model, and Claude fixed
the failures from my service log.

The first real run got 7 of the 10 sample queries right. What went wrong, now covered by tests named `test_real_run_*`:

- **Query 3:** the model subtracted 9.0 from 11.2 itself, so the number check rejected its answer. The tool now
  returns the difference.
- **Query 4:** it described the SOP without reading it and invented a "more than 3 hours" condition. The number check
  stopped that answer. Now the SOP is always read first.
- **Query 5:** it passed the full team name to a field that did not accept it, and gave up. The tool now ignores
  details that it fills in itself.
- **Query 5, second run:** the order was created, but the answer said the facility manager "has been notified". Nothing
  here sends messages. Such claims are now rejected, and the tool says who still has to be contacted.

The time log is in [TIMELOG.md](TIMELOG.md).
