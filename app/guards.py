"""Checks made in code because a prompt alone cannot guarantee them."""
import re

CREATE = re.compile(r"\b(raise|create|open|log|file|submit|issue|make|place|generate|book|put in)\b"
                    r"[^.?!]{0,40}\b(work ?orders?|tickets?|wo|jobs?|it|one)\b", re.I)
NOT_A_REQUEST = re.compile(r"\b(don'?t|do not|not|never|should|shall|must|need(s|ed)? to|if|whether|why|"
                           r"how|when|who|did|has|have|was|were)\b", re.I)
YES = re.compile(r"^\W*(yes|yeah|yep|ok(ay)?|sure|please do|go ahead|do it|confirm(ed)?|proceed)\b", re.I)
OFFER = re.compile(r"work order[^.?!]*\?", re.I)


def asked_for_work_order(message, previous_answer=""):
    """True for a direct request, or a yes to the assistant's own offer.

    Errs towards False: a wrong no costs one confirmation, a wrong yes sends out a crew.
    """
    for sentence in re.split(r"[.?!;\n]+", message):
        if CREATE.search(sentence) and not NOT_A_REQUEST.search(sentence):
            return True
    return bool(YES.search(message) and not NOT_A_REQUEST.search(message)
                and OFFER.search(previous_answer))


IDENTIFIERS = re.compile(r"\b(GIFT-\w+|SOP-\w+|WO-\d+|PLB-\d+|P[1-9])\b", re.I)
NOISE = re.compile(r"PM\s?2\.5|\b(tower|data centre|data center)\s\d+\b|m[23]\b|^\s*\d+[.)]\s", re.I | re.M)


def _identifiers(text):
    return {m.upper() for m in IDENTIFIERS.findall(text)}


def _numbers(text):
    """Yields (written form, value, decimals). 4 pm becomes 16 so it matches 16:00."""
    text = NOISE.sub(" ", IDENTIFIERS.sub(" ", text))

    def clock(m):
        return f" {int(m[1]) % 12 + (12 if m[3].lower() == 'p' else 0)}{m[2] or ''} "
    text = re.sub(r"\b(\d{1,2})(:\d\d)?\s*([ap])\.?m\b\.?", clock, text, flags=re.I)
    text = re.sub(r"\b(\d{1,2}):00\b", r" \1 ", text)
    for raw in re.findall(r"\d+(?:,\d{2,3})*(?:\.\d+)?", text):
        plain = raw.replace(",", "")
        yield raw, float(plain), len(plain.partition(".")[2])


def ungrounded(answer, evidence):
    """Numbers and IDs in the answer that no tool result (or the user) supplied."""
    known = {v for _, v, _ in _numbers(evidence)}
    bad = sorted(_identifiers(answer) - _identifiers(evidence))
    for raw, value, places in _numbers(answer):
        # Rounding a tool value is fine. Single digits must match exactly.
        slack = 0.5 * 10 ** -places + 1e-9 if places or value >= 10 else 1e-9
        if not any(abs(k - value) <= slack for k in known):
            bad.append(raw)
    return bad


NEGATED = re.compile(r"\b(no|not|none|never|cannot|unable)\b|n't\b|n’t\b", re.I)
DONE = r"(?:\bI|have|has|been|was|were|is|are|successfully|now)\s+(?:successfully\s+)?"
MADE = re.compile(DONE + r"(created|raised|logged|opened|submitted|filed|issued)\b", re.I)
GONE = re.compile(DONE + r"(deleted|removed|cancelled|canceled|closed|cleared|erased)\b", re.I)


TOLD = re.compile(r"\b(?:I|have|has|been|was|were|now)\s+(?:already\s+)?"
                  r"(notified|informed|alerted|contacted|emailed)\b", re.I)


def false_claims(answer, order_exists):
    """Actions the answer says happened that did not. No tool can delete or send messages, so
    those claims are always false."""
    out = []
    for s in re.split(r"(?<=[.!?])\s+|\n+", answer):
        if NEGATED.search(s):
            continue
        if TOLD.search(s):
            out.append("someone was notified (nobody was; the user has to do it)")
        if not re.search(r"work ?orders?|ticket", s, re.I):
            continue
        if MADE.search(s) and not order_exists:
            out.append("a work order was created")
        if GONE.search(s):
            out.append("work orders were deleted or closed")
    return out


def refuses_change(answer):
    return bool(NEGATED.search(answer) and re.search(r"\b(delet|chang|edit|cancel|remov|modif)", answer, re.I))
