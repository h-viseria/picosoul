# Local models on PicoSoul (slow laptops)

## Why “Hi” times out on Qwen 3.5 4B

Every chat (even “Hi”) sends a **large system prompt** (tool list + routing). On an
**AMD E1 / 4 GB / 2 threads** machine, evaluating ~2–3k prompt tokens on a **4B**
GGUF can take many minutes — the HTTP client used to give up at 120 s.

Use a **smaller** model on that hardware. Prefer intents (disk, Wi‑Fi, …) which
need **no** LLM.

## What to pick

| Model | Size (Q4_K_M) | On E1 / 4 GB | Notes |
|-------|---------------|--------------|--------|
| **Qwen2.5-1.5B-Instruct** | ~1.1 GB | **Best default** | Good instructions, fits RAM |
| **Llama 3.2 1B Instruct** | ~0.8 GB | Fast / OK quality | Fine “Llama” choice |
| **Qwen2.5-0.5B-Instruct** | ~0.4 GB | Fastest | Weaker reasoning |
| Qwen3.5-4B | ~2.7 GB | Too slow | Needs a stronger CPU |
| Gemma 2 / 4 (larger) | big | Avoid on E1 | Heavy for this laptop |

If you meant **Gemma** vs **Llama**: pick **Llama 3.2 1B** (or Qwen 1.5B), not a
big Gemma.

## Interactive setup (recommended)

On PicoSoul:

```bash
picosoul-setup-llm
```

From the repo (dev):

```bash
./scripts/distro/setup_llm.sh
```

Pick **local** (1.5B / 0.5B / Llama 1B / 4B) or **cloud** (Gemini / Groq / OpenRouter / custom), paste a key if needed. Writes `/var/lib/picosoul/config.local.toml`.

## Default (current payload)

Payload `config.local.toml` now points at **Qwen2.5-1.5B**. Rebuild/redeploy the
payload, then restart the agent — it should **ask to download** the 1.5B file
(the old 4B GGUF is a different filename and is left unused).

### Already have the old 4B and still see it?

Persistence may still be running an **old** squashfs, or a sticky override.

```bash
# Force the 1.5B path on this stick (survives reboot; overrides payload)
sudo tee /var/lib/picosoul/config.local.toml <<'EOF'
[llm.local]
model_name = "Qwen2.5-1.5B-Instruct (Q4_K_M)"
model_path = "/var/lib/picosoul/models/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"
download_url = "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
download_on_missing = true
extra_args = "-c 4096 -ngl 0 -t 2"
EOF
pkill -f llama-server
# restart picosoul-agent — answer Yes to download
```

Check what the agent loaded: the startup line `local-llama: model_path=...`.

Or use cloud: `provider = "api"` with an API key (instant on weak hardware).
