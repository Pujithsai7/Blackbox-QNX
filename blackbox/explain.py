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
Answer in plain text without any formatting, in three parts: the chain of events in 2-4 sentences, then
"Probable cause:" in one sentence, then "Unknown:" with what the recording cannot show."""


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

    It catches invented times, sizes, processes and deadlocks, and a wrong culprit. It cannot judge the wording.
    """
    known = " ".join(facts)
    numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", known)}
    bad = [n for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", text) if float(n) not in numbers]
    bad += [n for n in names if re.search(rf"\b{re.escape(n)}\b", text) and n not in known]
    if "deadlock" in text.lower() and "deadlock" not in known:
        bad.append("deadlock")
    out = [f"'{b}' is not in the recorded facts" for b in sorted(set(bad))]
    cause = re.search(r"probable cause:(.*?)(?:unknown:|$)", text, re.I | re.S)
    if root and not (cause and re.search(rf"\b{re.escape(root)}\b", cause.group(1))):
        out.append(f"the probable cause does not name {root}, where the recorded chain starts")
    return out
