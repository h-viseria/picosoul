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

## If libs are missing

Rebuild/update the **payload** after pulling these changes. On a running stick without a new payload yet:

```bash
sudo apt-get install -y libportaudio2
pip3 install --target /var/lib/picosoul/vendor vosk sounddevice
# then ensure PYTHONPATH includes that dir (picosoul-agent already prefers payload vendor;
# for a quick test: export PYTHONPATH=/var/lib/picosoul/vendor:$PYTHONPATH)
```
