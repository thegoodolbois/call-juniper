# Architecture

| Piece | What it does |
|---|---|
| Twilio Programmable Voice | Phone number, speech recognition (`<Gather input="speech" speechTimeout="auto">`), Amazon Polly neural voice (`<Say voice="Polly.Joanna-Neural">`) |
| `app.py` | Tiny HTTP server (standard library). Keeps per-call memory (last 8 lines), builds the prompt, never blocks a webhook |
| OpenRouter (free) | `nvidia/nemotron-3.5-lightning:free`, reasoning off: about 2 s per answer. Key capped at $0 |
| Ollama (fallback) | Local model if the cloud one fails. Swap with `JUNIPER_MODEL` |
| HTTPS tunnel | Exposes `app.py` to Twilio (cloudflared quick tunnel in our setup) |

## Latency trick

Twilio expects TwiML back quickly. A small local model can take a few seconds, so `/turn` returns at once:

```xml
<Response><Pause length="1"/><Redirect method="POST">/wait</Redirect></Response>
```

`/wait` repeats that loop until the answer is ready (after ~24 s Juniper says "give me one more second"),
then returns `<Say>` + the next `<Gather>`.

## Call flow

```
/voice  -> Say greeting + Gather(speech) --> /turn
/turn   -> start model thread, Pause 1 s, Redirect --> /wait
/wait   -> answer ready?  yes: Say answer + Gather --> /turn
                          no:  Pause 1 s, Redirect --> /wait
/status -> call ended: forget the call's memory
```
