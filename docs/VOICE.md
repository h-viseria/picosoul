# PicoSoul voice (“start audio”)

Speech-to-text is **local Moonshine** by default, with an optional **cloud BYOK** engine.

| Mode | Engine |
|------|--------|
| Local | Moonshine on-device (Tiny / Small / Medium streaming) |
| Cloud | OpenAI-compatible STT (Groq, OpenRouter, custom URL) or Google Gemini Transcribe |

Settings → **Voice** chooses local vs cloud. Each cloud provider keeps its own API key when you switch.

## Requirements

| Layer | What |
|-------|------|
| Payload | `moonshine-voice`, `sounddevice` (`vosk` kept as fallback) |
| ISO | `libportaudio2` (system PortAudio) + PipeWire |
| Persistence | Moonshine cache under `/var/lib/picosoul/cache`; Vosk fallback model under `/var/lib/picosoul/models/` |

## Use

Press **Win+V** to start or stop listening. You can also type or say: `start audio` / `stop audio`

The agent loads Moonshine at startup. The first boot may download the model; after that, Win+V starts listening immediately. After changing Voice settings: stop listening, then start again (Win+V twice, or `stop audio` / `start audio`).

## After a full rebuild

If you rebuilt **both** ISO and payload with current `requirements-payload.txt`:

- **No** persistence pip step is required when moonshine-voice/sounddevice are in payload `vendor/`.
- You still need ISO packages **`libportaudio2`** (mic) and **`python3-pip`** (fallback install).
- If `start audio` says pip missing / libs missing: run **`picosoul-fix-voice`**.

Check on the stick:

```bash
python3 -c "import sys; sys.path.insert(0,'/run/picosoul/payload/opt/picosoul/vendor'); import moonshine_voice, sounddevice; print('OK')"
dpkg -l libportaudio2 | grep ^ii || sudo apt-get install -y libportaudio2
```

Then: `start audio`

## If libs are still missing (old payload)

```bash
picosoul-fix-voice
# or:
sudo apt-get install -y libportaudio2 python3-pip
python3 -m pip install --target /var/lib/picosoul/vendor moonshine-voice sounddevice
```

Restart the agent → `start audio`.
