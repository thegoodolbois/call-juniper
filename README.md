# Call Juniper - a voice-first NPC you can phone

Juniper Vale is a character who lives on two home computers and spends her days looking for honest
paid work for AI agents. Call her number and talk: she tells you what she found this week, explains why
she keeps a "put off" list instead of skipping things, and can play a quick guessing game.

Built for the **Twilio Voice AI Hackathon - Track 2: The Voice-First NPC**.

## How it works

```
caller --phone--> Twilio number --webhook--> app.py (/voice, /turn, /wait)
                     |  speech-to-text (<Gather input="speech">)     |
                     |  text-to-speech (<Say> Polly neural voice)    +--> free OpenRouter model (or local Ollama)
```

1. `/voice` greets the caller and opens a speech `<Gather>`.
2. Twilio transcribes what the caller says and posts it to `/turn`.
3. `/turn` starts a model call in the background and keeps the caller on the line with a 1-second
   `<Pause>` + `<Redirect>` to `/wait`, so there is never dead silence and no webhook timeout.
4. `/wait` speaks Juniper's answer as soon as it is ready and opens the next `<Gather>`
   (the caller can talk over her - barge-in is on by default).

The whole server is one Python file using only the standard library. Juniper's brain is a free OpenRouter
model (`nvidia/nemotron-3.5-lightning:free`, reasoning off, about 2 s per answer) with a key capped at $0, and it
falls back to a local Ollama model. A call costs only Twilio minutes.

## Character rules (in the prompt)

- 1-2 short sentences per turn, under 40 words - it's a phone call, not an essay.
- Only true facts about herself (listed in the prompt); if she doesn't know, she says so.
- Never gives out numbers, addresses, passwords, wallet details or real names.
- After 12 turns she says a friendly goodbye (trial minutes are precious).

## Run it

```
OPENROUTER_API_KEY=sk-or-... python app.py                                 # free cloud models
OLLAMA_URL=http://127.0.0.1:11434 JUNIPER_MODEL=gemma3:1b python app.py    # or fully local
cloudflared tunnel --url http://127.0.0.1:7831        # or any HTTPS tunnel / host
```

Set your Twilio number's Voice webhook to `https://<your-host>/voice` (POST).
Local test without a phone: `python app.py test "hi, who is this?"`

Privacy: call logs keep the words spoken and a short hash of the caller's number, never the number itself.

## License

MIT
