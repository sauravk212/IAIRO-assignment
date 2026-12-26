"""Builds the message list for one model call and keeps it inside the context window.

Newest turns are kept in full, older ones keep only one-line tool summaries, and the
oldest are replaced by a short note. No extra model call is spent on summarising.
"""
import json

from . import config
from .tools import SCHEMAS

FULL_TURNS = 2


def tokens(obj) -> int:
    """Deliberate over-estimate (3 characters a token; English is nearer 4)."""
    return len(json.dumps(obj, ensure_ascii=False)) // 3


def budget() -> int:
    return config.NUM_CTX - config.MAX_OUTPUT_TOKENS - tokens(SCHEMAS)


def call_messages(call, full=True):
    result = call["result"] if full else {"summary": call["result"]["summary"][:400]}
    return [{"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": call["name"], "arguments": call["arguments"]}}]},
            {"role": "tool", "tool_name": call["name"],
             "content": json.dumps(result, ensure_ascii=False)}]


def turn_messages(turn, full):
    out = [{"role": "user", "content": turn["user"]}]
    for call in turn["calls"]:
        out += call_messages(call, full)
    return out + [{"role": "assistant", "content": turn["answer"]}]


def note(dropped):
    """What survives from turns that no longer fit."""
    if not dropped:
        return ""
    asked = "; ".join(t["user"][:100] for t in dropped[-4:])
    orders = [c["result"]["summary"][:120] for t in dropped for c in t["calls"]
              if c["name"] == "create_work_order" and c["ok"]][-4:]
    return ("\n\nEarlier in this session the user asked: " + asked
            + (". Work orders: " + " ".join(orders) if orders else ""))


def build(system, turns, user, current):
    """`current` holds this request's messages so far: tool calls, results, corrections."""
    current = [dict(m) for m in current]
    for drop in range(len(turns) + 1):
        kept = turns[drop:]
        for full_turns in range(FULL_TURNS, -1, -1):
            msgs = [{"role": "system", "content": system + note(turns[:drop])}]
            for i, t in enumerate(kept):
                msgs += turn_messages(t, full=i >= len(kept) - full_turns)
            msgs += [{"role": "user", "content": user}, *current]
            if tokens(msgs) <= budget():
                return msgs
    # Only this request is left and it is still too long: shorten its oldest tool results.
    for m in current:
        if m["role"] == "tool":
            m["content"] = json.dumps({"summary": json.loads(m["content"])["summary"][:300]},
                                      ensure_ascii=False)
            msgs = [msgs[0], {"role": "user", "content": user}, *current]
            if tokens(msgs) <= budget():
                break
    return msgs
