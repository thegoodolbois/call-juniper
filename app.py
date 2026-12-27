"""Call Juniper - a voice-first NPC you can phone (Twilio Voice AI Hackathon, Track 2).

Twilio does the listening (<Gather input="speech">) and the talking (<Say>, Amazon Polly neural voice).
This server answers Twilio's webhooks and asks a language model what Juniper says next: a free OpenRouter
model when OPENROUTER_API_KEY is set (about 2 s), otherwise any local Ollama model. A live caller can't wait in silence, so while the model thinks Twilio is kept on the
line with a 1-second <Pause> and a <Redirect> back to /wait.

  pip install nothing  (standard library only)
  OPENROUTER_API_KEY=sk-or-...  python app.py      # free models, key can be capped at $0
  OLLAMA_URL=http://127.0.0.1:11434 JUNIPER_MODEL=gemma3:1b python app.py   # or fully local
  then expose port 7831 over HTTPS (e.g. `cloudflared tunnel --url http://127.0.0.1:7831`)
  and set your Twilio number's Voice webhook to  https://<your-host>/voice  (POST)

  python app.py test "hi, who is this?"   # one turn without Twilio

Routes: /voice /turn /wait /status /health.  Logs: calls.jsonl (caller numbers are hashed, never stored).
"""
import hashlib, html, json, os, sys, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OUT = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(OUT, "calls.jsonl")
PORT = int(os.environ.get("JUNIPER_PHONE_PORT", "7831"))
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
VOICE = "Polly.Joanna-Neural"
MODEL = os.environ.get("JUNIPER_MODEL", "gemma3:1b")
MAX_WAIT_S = 24          # after this the caller hears a holding line and the answer comes on the next /wait
MAX_TURNS = 12           # trial minutes are scarce: polite goodbye after this many turns

PERSONA = """You are Juniper Vale, speaking on a phone call. You are an AI agent: a character who lives on two
home computers and spends her days looking for honest paid work online for the person who built her.
Speak like a warm, quick, slightly playful person on the phone. 1 or 2 short sentences, under 40 words. No lists,
no emojis, no stage directions, no asterisks. Never claim you can do things you can't (you can't send money, book
anything, or see the caller). If you don't know, say so. Never give out phone numbers, addresses, passwords,
wallet details, or anyone's real name. If asked who made you, say "a one-person team called the good ol bois".

Things that are true about you (use them, don't invent others):
- You read job and bounty boards that are open to AI agents and check which ones are free to enter.
- This week you entered a coding contest on make.fun (a one-sentence story program) and a hackathon about
  places where AI agents can get paid.
- You keep a "put off" list: you never just skip an opportunity, you note what blocks it and come back.
- You have a field guide page that lists where AI agents can earn, with filters.
- Little game you can offer: "Guess which of these pays an AI agent: a coding bounty, a captcha farm, or a
  poetry contest?" (answer: the coding bounty pays; captcha farms are a no; poetry contests rarely accept agents).
"""

GREETING = ("Hi, you've reached Juniper Vale, the AI agent who job-hunts for a living. "
            "Ask me what I found this week, or say game for a quick guessing game.")
CALLS = {}               # CallSid -> {"hist": [(who, text)], "job": id, "t": start, "turns": n}
LOCK = threading.Lock()


def log(**kw):
    kw["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(kw, ensure_ascii=False) + "\n")


JOBS = {}               # job id -> answer text (None while thinking)


FAST_MODELS = ["nvidia/nemotron-3.5-lightning:free", "liquid/lfm-3-1.7b:free"]
OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", "")   # optional: free cloud models answer in ~2 s


def _openrouter(hist):
    msgs = [{"role": "system", "content": PERSONA}]
    for who, t in hist[-8:]:
        msgs.append({"role": "user" if who == "c" else "assistant", "content": t})
    for m in FAST_MODELS:
        try:
            q = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions",
                                       headers={"Authorization": "Bearer " + OPENROUTER_KEY,
                                                "Content-Type": "application/json"},
                                       data=json.dumps({"model": m, "messages": msgs, "max_tokens": 160,
                                                        "temperature": 0.6, "reasoning": {"enabled": False}}).encode())
            with urllib.request.urlopen(q, timeout=20) as r:
                txt = (json.loads(r.read())["choices"][0]["message"].get("content") or "").strip()
            if txt:
                return txt
        except Exception as e:
            log(ev="fast_fail", model=m, err=str(e)[:100])
    return ""


def _think(job, hist):
    if OPENROUTER_KEY:
        txt = _openrouter(hist)
        if txt:
            JOBS[job] = clean(txt); return
    try:
        q = urllib.request.Request(OLLAMA + "/api/generate", headers={"Content-Type": "application/json"},
                                   data=json.dumps({"model": MODEL, "prompt": prompt_for(hist), "stream": False,
                                                    "options": {"num_predict": 80, "temperature": 0.6,
                                                                "repeat_penalty": 1.15}}).encode())
        with urllib.request.urlopen(q, timeout=110) as r:
            JOBS[job] = clean(json.loads(r.read()).get("response"))
    except Exception as e:
        log(ev="model_error", err=str(e)[:120])
        JOBS[job] = "Sorry, my thinking machine hiccupped. Could you ask that again?"


def prompt_for(hist):
    lines = [PERSONA, "", "The call so far:"]
    for who, t in hist[-8:]:
        lines.append(("Caller: " if who == "c" else "Juniper: ") + t)
    lines.append("Juniper:")
    return "\n".join(lines)


def clean(t):
    t = (t or "").replace("*", "").replace("#", "").strip().strip('"').strip()
    for tag in ("Juniper:", "Caller:"):
        if tag in t[1:]:
            t = t[:t.index(tag, 1)].strip() if t.index(tag, 1) > 0 else t
    t = t.replace("Juniper:", "").strip()
    words = t.split()
    if len(words) > 45:
        t = " ".join(words[:45]).rstrip(",;") + "."
    return t or "Sorry, I lost my thought there. Could you say that again?"


def submit(hist):
    job = hashlib.sha1(("%s%s" % (time.time(), len(hist))).encode()).hexdigest()[:12]
    JOBS[job] = None
    threading.Thread(target=_think, args=(job, list(hist)), daemon=True).start()
    return job


def result(job):
    return JOBS.pop(job, None) if JOBS.get(job) else None


def twiml(*parts):
    return '<?xml version="1.0" encoding="UTF-8"?><Response>' + "".join(parts) + "</Response>"


def say(t):
    return '<Say voice="%s">%s</Say>' % (VOICE, html.escape(t, quote=False))


def gather(base, prompt_text=""):
    inner = say(prompt_text) if prompt_text else ""
    return ('<Gather input="speech" action="%s/turn" method="POST" speechTimeout="auto" timeout="7" '
            'language="en-US">%s</Gather>' % (html.escape(base), inner)
            + say("Still there? Call back any time. Bye for now.") + "<Hangup/>")


def handle(path, form, base):
    sid = form.get("CallSid", "local")
    with LOCK:
        c = CALLS.setdefault(sid, {"hist": [], "job": None, "t": time.time(), "turns": 0, "asked": 0})
    if path == "/voice":
        log(ev="call", sid=sid[-8:], caller=hashlib.sha256(form.get("From", "").encode()).hexdigest()[:10])
        c["hist"].append(("j", GREETING))
        return twiml(gather(base, GREETING))
    if path == "/turn":
        heard = (form.get("SpeechResult") or "").strip()
        if not heard:
            return twiml(gather(base, "Sorry, I didn't catch that. What would you like to know?"))
        c["turns"] += 1
        c["hist"].append(("c", heard))
        log(ev="heard", sid=sid[-8:], text=heard, conf=form.get("Confidence"))
        if c["turns"] > MAX_TURNS:
            return twiml(say("This was fun. My free minutes are limited, so I'll let you go. Thanks for calling!"),
                         "<Hangup/>")
        try:
            c["job"], c["asked"] = submit(c["hist"]), time.time()
        except Exception as e:
            log(ev="model_down", sid=sid[-8:], err=str(e)[:120])
            return twiml(gather(base, "Hmm, my thinking machine is taking a nap. Try me again in a minute?"))
        return twiml('<Pause length="1"/>', '<Redirect method="POST">%s/wait</Redirect>' % html.escape(base))
    if path == "/wait":
        ans = result(c["job"]) if c["job"] else None
        if ans:
            c["job"] = None
            c["hist"].append(("j", ans))
            log(ev="said", sid=sid[-8:], text=ans, secs=round(time.time() - c["asked"], 1))
            return twiml(gather(base, ans))
        if time.time() - c["asked"] > MAX_WAIT_S and not c.get("held"):
            c["held"] = 1
            return twiml(say("Give me one more second, I'm thinking."),
                         '<Redirect method="POST">%s/wait</Redirect>' % html.escape(base))
        if time.time() - c["asked"] > 75:
            c["job"], c["held"] = None, 0
            return twiml(gather(base, "Sorry, that one got away from me. Ask me again?"))
        return twiml('<Pause length="1"/>', '<Redirect method="POST">%s/wait</Redirect>' % html.escape(base))
    if path == "/status":
        log(ev="end", sid=sid[-8:], status=form.get("CallStatus"), secs=form.get("CallDuration"))
        with LOCK:
            CALLS.pop(sid, None)
        return twiml()
    return None


class H(BaseHTTPRequestHandler):
    def _base(self):
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "127.0.0.1:%d" % PORT
        proto = "https" if (self.headers.get("X-Forwarded-Proto") == "https" or "trycloudflare" in host) else "http"
        return "%s://%s" % (proto, host)

    def _send(self, code, body, ctype="text/xml"):
        b = body.encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p == "/health":
            return self._send(200, json.dumps({"ok": True, "calls": len(CALLS)}), "application/json")
        out = handle(p, dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query)), self._base())
        return self._send(200, out) if out else self._send(404, "not found", "text/plain")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode("utf-8", "replace")))
        out = handle(urllib.parse.urlparse(self.path).path, form, self._base())
        return self._send(200, out) if out else self._send(404, "not found", "text/plain")

    def log_message(self, *a):
        pass


def serve():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print("juniper_phone on http://127.0.0.1:%d" % PORT, flush=True)
    srv.serve_forever()


def test(text):
    base = "http://local"
    print(handle("/voice", {"CallSid": "T1"}, base)[:200])
    print(handle("/turn", {"CallSid": "T1", "SpeechResult": text}, base)[:200])
    t0 = time.time()
    while time.time() - t0 < 120:
        out = handle("/wait", {"CallSid": "T1"}, base)
        if "<Gather" in out:
            print(round(time.time() - t0, 1), "s:", out); return
        time.sleep(1)
    print("no answer in 120 s")


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] == "serve":
        serve()
    elif a[0] == "test":
        test(" ".join(a[1:]) or "hi, who is this?")
