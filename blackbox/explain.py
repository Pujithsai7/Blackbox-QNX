"""AI investigator. It only explains facts that analyze.py already established, and its text is checked afterwards.

Talks to any OpenAI-compatible endpoint; the default is a local Ollama, so nothing leaves the PC.
"""

import json
import os
import re
import urllib.request

SYSTEM = """You are an accident investigator writing up a failure in an embedded QNX system.
You receive facts extracted from a flight recording.
Rules:
- Use only these facts. Keep every time and process name exactly as given.
- A process that waited on the failed one is a victim, not a cause.
- Say who waited on whom exactly as the facts do, one pair at a time. Never shorten the chain.
- The facts show what happened, not why. Never say that memory growth or anything else made a process crash or hang.
Answer in plain text without any formatting, in three parts: the chain of events in 2-4 sentences, then
"Probable cause:" naming the process where the chain starts and what it did, in one sentence, then "Unknown:" with what the recording cannot show."""


def explain(facts):
    url = os.environ.get("BLACKBOX_LLM_URL", "http://localhost:11434/v1")
    body = {
        "model": os.environ.get("BLACKBOX_LLM_MODEL", "qwen2.5-coder:7b"),
        "temperature": 0,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": "\n".join(f"- {f}" for f in facts)}],
    }
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {os.environ.get('BLACKBOX_LLM_KEY', '')}"}
    req = urllib.request.Request(f"{url}/chat/completions", json.dumps(body).encode(), headers)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)["choices"][0]["message"]["content"].strip()


def problems(text, facts, names, root):
    """List where the AI text departs from the facts. `root` is the process analyze.py found, None for a deadlock.

    It catches invented times, sizes, processes, waits and deadlocks, a wrong culprit, and memory growth presented as the
    cause. It cannot judge every wording.
    """
    known = " ".join(facts)
    numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", known)}
    bad = [n for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", text) if float(n) not in numbers]
    bad += [n for n in names if re.search(rf"\b{re.escape(n)}\b", text) and n not in known]
    if "deadlock" in text.lower() and "deadlock" not in known:
        bad.append("deadlock")
    out = [f"'{b}' is not in the recorded facts" for b in sorted(set(bad))]
    claims = re.split(r"unknown:", text, flags=re.I)[0]
    waits = _waits(known, names)
    out += [f"the recording does not show {a} waiting on {b}" for a, b in sorted(_waits(claims, names) - waits)]
    if any(re.search(r"\bmemory\b", s, re.I) and re.search(r"\b(caus\w+|due to|because|led to|leading to|result\w*)\b", s, re.I)
           for s in re.split(r"(?<=\.)\s+|probable cause:", claims, flags=re.I)):
        out.append("it blames memory use, but the recording only shows that memory grew")
    cause = re.search(r"probable cause:(.*?)(?:unknown:|$)", text, re.I | re.S)
    if root and not (cause and re.search(rf"\b{re.escape(root)}\b", cause.group(1))):
        out.append(f"the probable cause does not name {root}, where the recorded chain starts")
    return out


def _waits(text, names):
    """Return the (who, on whom) pairs that a text claims, such as "sensor and brake were waiting on the logger"."""
    name = r"\b(?:" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")\b"
    gap = rf"(?:(?!{name}|\.\s).)"
    claim = rf"({name}(?:(?:,| and|, and) (?:the )?{name})*){gap}*?\bwait\w*{gap}{{0,20}}?\b(?:on|for)\b{gap}{{0,40}}?({name})"
    return {(who, m[2]) for m in re.finditer(claim, text, re.S) for who in re.findall(name, m[1])}
