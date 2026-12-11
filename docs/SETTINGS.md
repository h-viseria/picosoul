# PicoSoul Settings (HTML + MCP)

Chrome-style settings UI for LLM, default apps, desktop, and optional Telegram.
Lives in the **payload** (not the thin ISO). Values persist under `/var/lib/picosoul/`.

**LLM modes:** local GGUF · OpenAI-compatible cloud (OpenAI / Gemini / Groq / OpenRouter) · **Anthropic Claude**.

## Open the UI

- Desktop icon: **Settings** (also **LLM setup** / **Default apps**)
- Shell: `picosoul-settings` or `picosoul-agent --settings`
- Agent chat: `open settings`

Serves `http://127.0.0.1:8765/` from the payload Python stdlib HTTP server.

**Keep the Settings / agent window open** — closing it stops the local server
(Brave will then say “site can’t be reached”).

Quick check:

```bash
picosoul-settings
# in another terminal:
curl -s http://127.0.0.1:8765/api/health
```


## MCP (stdio)

```bash
picosoul-agent --settings-mcp
# or once payload is mounted:
python3 -m osagent.settings --mcp
```

Tools: `settings_get`, `settings_set_llm`, `settings_set_default_app`,
`settings_apply_defaults`, `settings_set_wallpaper`, `settings_open_ui`,
`settings_set_telegram`.

## Telegram (optional)

Settings → **Telegram**: enable, paste `@BotFather` token, add your **numeric**
user id(s) to allow-from. Config: `/var/lib/picosoul/telegram.json`.

While `picosoul-agent` is running, allowlisted DMs are handled like local chat
(intents without LLM; free-form needs a model/API). Destructive tools stay off
unless you enable that checkbox.

## Agent tools

Same backend: `settings.open`, `settings.set_llm`, `settings.set_wallpaper`,
`apps.defaults`.

## Persistence files

| File | Purpose |
|------|---------|
| `/var/lib/picosoul/config.local.toml` | LLM provider / model / API key |
| `/var/lib/picosoul/default_apps.json` | File-type → app prefs |
| `/var/lib/picosoul/wallpaper.png` | Custom wallpaper copy |
| `~/.icewm/prefoverride` | Active IceWM background |

ISO only ships tiny `.desktop` + `picosoul-settings` wrapper (a few KB).
