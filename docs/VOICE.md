# PicoSoul voice (“start audio”)

Speech-to-text via **Vosk** + mic capture via **sounddevice** (PortAudio).

## Requirements

| Layer | What |
|-------|------|
| Payload | `vosk`, `sounddevice` in `requirements-payload.txt` → vendor/ |
| ISO | `libportaudio2` (system PortAudio) + PipeWire |
| Persistence | Vosk model under `/var/lib/picosoul/models/vosk-model-small-en-us-0.15` |

## Use

Type or say: `start audio` / `stop audio`

First start may download the small English model (~40 MB) into the state dir.

## After a full rebuild

If you rebuilt **both** ISO and payload with current `requirements-payload.txt`:

- **No** persistence pip step is required when vosk/sounddevice are in payload `vendor/`.
- You still need ISO packages **`libportaudio2`** (mic) and **`python3-pip`** (fallback install).
- If `start audio` says pip missing / libs missing: run **`picosoul-fix-voice`** (installs pip + vosk into persistence).

Check on the stick:

```bash
python3 -c "import sys; sys.path.insert(0,'/run/picosoul/payload/opt/picosoul/vendor'); import vosk, sounddevice; print('OK', vosk.__version__)"
dpkg -l libportaudio2 | grep ^ii || sudo apt-get install -y libportaudio2
```

Then: `start audio`

## If libs are still missing (old payload)

`start audio` auto-installs into `/var/lib/picosoul/vendor` (needs network + pip).

```bash
picosoul-fix-voice
# or:
sudo apt-get install -y libportaudio2 python3-pip
python3 -m pip install --target /var/lib/picosoul/vendor vosk sounddevice
```

Restart the agent → `start audio`.
