"""Where each of Murmur's AI jobs gets its model: the first "slots" of the plug-in-anything app.

Jobs:   editor  (cleaning up dictations)    ask  (Ask Murmur and the agent)
Kinds:  builtin  Murmur's own private Ollama server (the default; models downloaded by Modules)
        ollama   any Ollama by address: another PC on your network with a bigger graphics card, by IP
        openai   any server that speaks the OpenAI chat API: LM Studio, llama.cpp, vLLM, Jan, a company's
                 server, or a paid cloud API if you choose one

A non-builtin source gets what that job sends: your dictations for the editor; your question plus what the
screen memory found for Ask. The app says so before you save one, and louder when it isn't on this PC or
your own network.

Every source answers in one shape, Ollama's: {"role", "content", "tool_calls": [{"function": {"name",
"arguments": dict}}]}, so the agent loop doesn't care which kind it talks to.
"""
import ipaddress
import json
import re
import time
import urllib.parse

import requests

JOBS = {"editor": "Cleanup", "ask": "Ask Murmur and the agent"}
KINDS = ("builtin", "ollama", "openai")


def spec(cfg, job):
    s = dict(cfg.get(job + "_source") or {})
    s["kind"] = s.get("kind") if s.get("kind") in KINDS else "builtin"
    return s


def external(cfg, job):
    return spec(cfg, job)["kind"] != "builtin"


def where(url):
    """'this PC', 'your network' or 'the internet', from the address alone."""
    host = urllib.parse.urlparse(url if "://" in url else "http://" + url).hostname or ""
    if host in ("localhost", "") or host.endswith(".localhost"):
        return "this PC"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "your network" if host.endswith((".local", ".lan", ".home")) or "." not in host else "the internet"
    if ip.is_loopback:
        return "this PC"
    return "your network" if ip.is_private or ip.is_link_local else "the internet"


def _base(url, kind):
    u = (url or "").strip().rstrip("/")
    if u and "://" not in u:
        u = "http://" + u
    if kind == "ollama":
        u = re.sub(r"/(v1|api)$", "", u)
        if not re.search(r":\d+$", urllib.parse.urlparse(u).netloc):
            u += ":11434"
    elif kind == "openai" and not u.endswith("/v1"):
        u += "/v1"
    return u


class Source:
    def __init__(self, s):
        self.kind = s.get("kind", "builtin")
        self.url = _base(s.get("url", ""), self.kind)
        self.model = (s.get("model") or "").strip()
        self.key = (s.get("key") or "").strip()

    def _headers(self):
        return {"Authorization": "Bearer " + self.key} if self.key else {}

    # ------------------------------------------------------------------ list models
    def models(self, timeout=5):
        if self.kind == "ollama":
            r = requests.get(self.url + "/api/tags", timeout=timeout)
            r.raise_for_status()
            return sorted(m["name"] for m in r.json().get("models", []))
        r = requests.get(self.url + "/models", headers=self._headers(), timeout=timeout)
        r.raise_for_status()
        return sorted(m["id"] for m in r.json().get("data", []))

    # ------------------------------------------------------------------ chat
    def chat(self, messages, max_tokens=400, temperature=0.0, tools=None, num_ctx=None, timeout=120):
        if self.kind == "ollama":
            body = {"model": self.model, "messages": messages, "stream": False, "think": False,
                    "options": {"temperature": temperature, "num_predict": max_tokens}}
            if num_ctx:
                body["options"]["num_ctx"] = num_ctx
            if tools:
                body["tools"] = tools
            r = requests.post(self.url + "/api/chat", json=body, timeout=timeout)
            if r.status_code == 400:                      # older Ollama or a model without "think"
                body.pop("think")
                r = requests.post(self.url + "/api/chat", json=body, timeout=timeout)
            r.raise_for_status()
            msg = r.json()["message"]
        else:
            body = {"model": self.model, "messages": to_openai(messages), "temperature": temperature,
                    "max_tokens": max_tokens, "stream": False}
            if tools:
                body["tools"] = tools
            r = requests.post(self.url + "/chat/completions", json=body, headers=self._headers(), timeout=timeout)
            r.raise_for_status()
            msg = from_openai(r.json()["choices"][0]["message"])
        msg["content"] = re.sub(r"(?s)<think>.*?</think>", "", msg.get("content") or "").strip()
        return msg


def to_openai(messages):
    """Ollama-style history -> OpenAI: tool-call arguments as JSON text, ids linking calls to results."""
    out, pending, n = [], [], 0
    for m in messages:
        m = dict(m)
        if m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                n += 1
                cid = c.get("id") or f"call_{n}"
                fn = c.get("function", {})
                args = fn.get("arguments", {})
                calls.append({"id": cid, "type": "function", "function": {
                    "name": fn.get("name", ""), "arguments": args if isinstance(args, str) else json.dumps(args)}})
                pending.append(cid)
            m["tool_calls"] = calls
            m.setdefault("content", "")
        elif m.get("role") == "tool":
            m = {"role": "tool", "content": m.get("content", ""), "tool_call_id": pending.pop(0) if pending else "call_0"}
        out.append(m)
    return out


def from_openai(msg):
    calls = []
    for c in msg.get("tool_calls") or []:
        fn = c.get("function", {})
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        calls.append({"id": c.get("id"), "function": {"name": fn.get("name", ""), "arguments": args}})
    out = {"role": "assistant", "content": msg.get("content") or ""}
    if calls:
        out["tool_calls"] = calls
    return out


def test(s):
    """Connect, list the models, and (if one is chosen) ask it for one short reply. For the app's Test button."""
    src = Source(s)
    res = {"ok": False, "models": [], "where": where(src.url), "url": src.url}
    t = time.time()
    try:
        res["models"] = src.models()
    except Exception as e:
        res["error"] = f"Couldn't reach {src.url}: {_short(e)}"
        return res
    if not src.model:
        res["ok"] = True
        res["note"] = f"Connected. {len(res['models'])} models found: pick one."
        return res
    try:
        t = time.time()
        reply = src.chat([{"role": "user", "content": "Reply with just the word: ready"}], max_tokens=8, timeout=90)
        res.update(ok=True, reply=reply["content"][:60], seconds=round(time.time() - t, 1))
    except Exception as e:
        res["error"] = f"Connected, but {src.model} didn't answer: {_short(e)}"
    return res


def _short(e):
    if isinstance(e, requests.ConnectionError):
        return "nothing answered there. Is the server running, and allowed through that PC's firewall?"
    if isinstance(e, requests.Timeout):
        return "it didn't answer in time"
    if isinstance(e, requests.HTTPError) and e.response is not None:
        try:
            return f"{e.response.status_code} {e.response.json().get('error', '')}".strip()[:160]
        except ValueError:
            return f"{e.response.status_code} {e.response.text[:120]}"
    return type(e).__name__ + (": " + str(e)[:120] if str(e) else "")
