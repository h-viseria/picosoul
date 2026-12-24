/* PicoSoul Settings UI */
const $ = (sel) => document.querySelector(sel);
const statusEl = $("#status");
let snapshot = null;

function setStatus(msg, kind) {
  statusEl.textContent = msg || "";
  statusEl.className = "status" + (kind ? " " + kind : "");
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok && data && data.message) throw new Error(data.message);
  return data;
}

function showSection(id) {
  document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
  const panel = document.getElementById("sec-" + id);
  const btn = document.querySelector('.nav-item[data-section="' + id + '"]');
  if (panel) panel.classList.add("active");
  if (btn) btn.classList.add("active");
  const titles = {
    llm: "LLM",
    voice: "Voice",
    apps: "Default apps",
    desktop: "Desktop",
    telegram: "Telegram",
    cloud: "Cloud",
    deep: "Deep Agent",
    system: "System",
  };
  $("#section-title").textContent = titles[id] || id;
}

function fillLlm(s) {
  const llm = s.llm;
  const prov = (llm.provider || "local").toLowerCase();
  if (prov === "api" || prov === "cloud") $("#llm-provider").value = "api";
  else if (prov === "anthropic" || prov === "claude") $("#llm-provider").value = "anthropic";
  else $("#llm-provider").value = "local";

  const localSel = $("#llm-local-preset");
  localSel.innerHTML = "";
  (llm.local_presets || []).forEach((p) => {
    const o = document.createElement("option");
    o.value = p.id;
    o.textContent = p.name;
    localSel.appendChild(o);
  });
  const match = (llm.local_presets || []).find((p) => llm.local.model_path.includes(p.file));
  if (match) localSel.value = match.id;
  $("#llm-local-hint").textContent = llm.local.file_present
    ? "Model file present: " + llm.local.model_path
    : "Model file not downloaded yet — agent can fetch it on start.";

  const cloudSel = $("#llm-cloud-preset");
  cloudSel.innerHTML = "";
  (llm.cloud_presets || []).forEach((p) => {
    const o = document.createElement("option");
    o.value = p.id;
    o.textContent = p.label;
    cloudSel.appendChild(o);
  });
  const cloudMatch = (llm.cloud_presets || []).find((p) => llm.api.base_url.includes(p.id) || llm.api.base_url === p.base_url);
  if (cloudMatch) cloudSel.value = cloudMatch.id;
  $("#llm-base-url").value = llm.api.base_url || "";
  $("#llm-model").value = llm.api.model || "";
  $("#llm-api-key").value = "";
  $("#llm-api-key").placeholder = llm.api.api_key_set ? "Key set (" + llm.api.api_key + ") — leave blank to keep" : "Paste key";

  const ant = llm.anthropic || {};
  const antSel = $("#llm-anthropic-preset");
  antSel.innerHTML = "";
  (llm.anthropic_presets || []).forEach((p) => {
    const o = document.createElement("option");
    o.value = p.id;
    o.textContent = p.label;
    antSel.appendChild(o);
  });
  const antMatch = (llm.anthropic_presets || []).find((p) => p.model === ant.model || p.id === ant.model);
  if (antMatch) antSel.value = antMatch.id;
  $("#llm-anthropic-model").value = ant.model || "";
  $("#llm-anthropic-key").value = "";
  $("#llm-anthropic-key").placeholder = ant.api_key_set
    ? "Key set (" + (ant.api_key || "••••") + ") — leave blank to keep"
    : "Paste Anthropic API key";

  const ctxInput = $("#llm-context-size");
  if (ctxInput) {
    const min = Number(llm.context_size_min || 4096);
    const max = Number(llm.context_size_max || 131072);
    ctxInput.min = String(min);
    ctxInput.max = String(max);
    const ctx = Number(llm.context_size || 4096);
    ctxInput.value = String(Number.isFinite(ctx) ? ctx : 4096);
  }
  toggleLlmFields();
}

function toggleLlmFields() {
  const mode = $("#llm-provider").value;
  $("#llm-local-fields").classList.toggle("hidden", mode !== "local");
  $("#llm-api-fields").classList.toggle("hidden", mode !== "api");
  $("#llm-anthropic-fields").classList.toggle("hidden", mode !== "anthropic");
}

function fillVoice(s) {
  const voice = s.voice || {};
  const prov = (voice.provider || "local").toLowerCase();
  $("#voice-provider").value = prov === "cloud" || prov === "api" ? "cloud" : "local";

  const localSel = $("#voice-local-preset");
  localSel.innerHTML = "";
  (voice.local_presets || []).forEach((p) => {
    const o = document.createElement("option");
    o.value = p.id;
    o.textContent = p.label;
    localSel.appendChild(o);
  });
  if (voice.local_model) localSel.value = voice.local_model;

  const cloudSel = $("#voice-cloud-preset");
  cloudSel.innerHTML = "";
  (voice.cloud_presets || []).forEach((p) => {
    const o = document.createElement("option");
    o.value = p.id;
    o.textContent = p.label;
    cloudSel.appendChild(o);
  });
  const cloud = voice.cloud || {};
  if (cloud.preset) cloudSel.value = cloud.preset;
  $("#voice-base-url").value = cloud.base_url || "";
  $("#voice-model").value = cloud.model || "";
  $("#voice-api-key").value = "";
  updateVoiceKeyPlaceholder();
  toggleVoiceFields();
}

function currentVoiceKeyInfo() {
  const voice = (snapshot && snapshot.voice) || {};
  const preset = $("#voice-cloud-preset").value || "custom";
  const keys = voice.keys || {};
  return keys[preset] || {};
}

function updateVoiceKeyPlaceholder() {
  const info = currentVoiceKeyInfo();
  $("#voice-api-key").placeholder = info.api_key_set
    ? "Key set (" + (info.api_key || "••••") + ") — leave blank to keep"
    : "Paste key";
}

function toggleVoiceFields() {
  const mode = $("#voice-provider").value;
  $("#voice-local-fields").classList.toggle("hidden", mode !== "local");
  $("#voice-cloud-fields").classList.toggle("hidden", mode !== "cloud");
}

function fillApps(s) {
  const host = $("#apps-list");
  host.innerHTML = "";
  (s.defaults.categories || []).forEach((cat) => {
    const card = document.createElement("div");
    card.className = "card";
    const title = document.createElement("strong");
    title.textContent = cat.label;
    const cur = document.createElement("p");
    cur.className = "hint";
    cur.textContent = "Current: " + cat.current_label;
    const row = document.createElement("div");
    row.className = "choice-row";
    cat.choices.forEach((ch) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip" + (ch.id === cat.current ? " active" : "") + (!ch.installed && ch.id !== "system" ? " missing" : "");
      chip.textContent = ch.label + (!ch.installed && ch.id !== "system" ? " *" : "");
      chip.title = ch.hint || ch.id;
      chip.addEventListener("click", async () => {
        setStatus("Saving " + cat.id + "…");
        try {
          const r = await api("/api/defaults", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ category: cat.id, app: ch.id, apply: true }),
          });
          setStatus(r.message || "Saved", r.ok ? "ok" : "err");
          await reload();
        } catch (e) {
          setStatus(String(e.message || e), "err");
        }
      });
      row.appendChild(chip);
    });
    card.appendChild(title);
    card.appendChild(cur);
    card.appendChild(row);
    host.appendChild(card);
  });
}

function fillDesktop(s) {
  $("#wall-path").value = s.desktop.wallpaper || "";
  $("#wall-current").textContent = s.desktop.wallpaper
    ? "Active: " + s.desktop.wallpaper
    : "Using solid brand blue";
}

function fillSystem(s) {
  $("#system-info").textContent = [
    "State dir:     " + s.system.state_dir,
    "Config local:  " + s.system.config_local,
    "Defaults JSON: " + s.defaults.path,
    "Telegram JSON: " + ((s.telegram && s.telegram.path) || ""),
    "Cloud OAuth:   " + ((s.cloud && s.cloud.path) || ""),
    "Deep Agent:    " + ((s.deep_agent && s.deep_agent.path) || ""),
    "",
    s.system.persistence_hint,
    "",
    "Agent chat: say 'open settings' or 'set photos to photocraft'",
    "MCP: python3 -m osagent.settings --mcp",
  ].join("\n");
}

function fillTelegram(s) {
  const tg = s.telegram || {};
  $("#tg-enabled").checked = !!tg.enabled;
  $("#tg-destructive").checked = !!tg.allow_destructive;
  $("#tg-allow").value = (tg.allow_from || []).join(", ");
  $("#tg-token").value = "";
  $("#tg-token").placeholder = tg.bot_token_set
    ? "Token set (" + (tg.bot_token || "••••") + ") — leave blank to keep"
    : "Paste bot token from @BotFather";
  $("#tg-hint").textContent = tg.hint || "";
  $("#tg-status").textContent = tg.ready
    ? "Status: ready (agent will listen while running)."
    : tg.enabled
      ? "Status: enabled but not ready — check token + allow_from."
      : "Status: disabled.";
}

function fillDeepAgent(s) {
  const d = s.deep_agent || {};
  $("#deep-enabled").checked = !!d.enabled;
  $("#deep-hint").textContent = d.hint || "";
  let st = d.enabled ? "Status: enabled." : "Status: disabled (default).";
  if (d.goose_installed) st += " Goose found: " + (d.goose_path || "yes") + ".";
  else st += " Goose CLI not on PATH yet.";
  if (d.error) st += " (" + d.error + ")";
  $("#deep-status").textContent = st;
}

function fillCloud(s) {
  const c = s.cloud || {};
  $("#cloud-hint").textContent = c.hint || "";
  $("#cloud-status").textContent = c.ready
    ? "Status: baked-in OAuth ready" + (c.source ? " (" + c.source + ")" : "") + " — open Cloud and Google-sign-in."
    : "Status: this build has no baked-in OAuth client — rebuild with Actions secrets or a local gitignored json.";
}

async function reload() {
  snapshot = await api("/api/snapshot");
  fillLlm(snapshot);
  fillVoice(snapshot);
  fillApps(snapshot);
  fillDesktop(snapshot);
  fillTelegram(snapshot);
  fillCloud(snapshot);
  fillDeepAgent(snapshot);
  fillSystem(snapshot);
}

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => showSection(btn.dataset.section));
});

$("#llm-provider").addEventListener("change", toggleLlmFields);
$("#voice-provider").addEventListener("change", toggleVoiceFields);
$("#voice-cloud-preset").addEventListener("change", () => {
  const id = $("#voice-cloud-preset").value;
  const p = (((snapshot || {}).voice || {}).cloud_presets || []).find((x) => x.id === id);
  if (p && id !== "custom") {
    $("#voice-base-url").value = p.base_url;
    $("#voice-model").value = p.model;
  }
  $("#voice-api-key").value = "";
  updateVoiceKeyPlaceholder();
});

$("#voice-save").addEventListener("click", async () => {
  const provider = $("#voice-provider").value;
  const body = { provider };
  if (provider === "cloud") {
    body.preset = $("#voice-cloud-preset").value;
    body.api_key = $("#voice-api-key").value;
    body.base_url = $("#voice-base-url").value;
    body.model = $("#voice-model").value;
  } else {
    body.local_model = $("#voice-local-preset").value;
  }
  setStatus("Saving Voice…");
  try {
    const r = await api("/api/voice", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    setStatus(r.message || "Saved", r.ok ? "ok" : "err");
    await reload();
  } catch (e) {
    setStatus(String(e.message || e), "err");
  }
});
$("#llm-cloud-preset").addEventListener("change", () => {
  const id = $("#llm-cloud-preset").value;
  const p = (snapshot.llm.cloud_presets || []).find((x) => x.id === id);
  if (p) {
    $("#llm-base-url").value = p.base_url;
    $("#llm-model").value = p.model;
  }
});
$("#llm-anthropic-preset").addEventListener("change", () => {
  const id = $("#llm-anthropic-preset").value;
  const p = (snapshot.llm.anthropic_presets || []).find((x) => x.id === id);
  if (p) $("#llm-anthropic-model").value = p.model;
});

$("#llm-save").addEventListener("click", async () => {
  const provider = $("#llm-provider").value;
  const body = {
    provider,
    context_size: Number($("#llm-context-size").value || 4096),
  };
  if (provider === "api") {
    body.preset = $("#llm-cloud-preset").value;
    body.api_key = $("#llm-api-key").value;
    body.base_url = $("#llm-base-url").value;
    body.model = $("#llm-model").value;
  } else if (provider === "anthropic") {
    body.preset = $("#llm-anthropic-preset").value;
    body.api_key = $("#llm-anthropic-key").value;
    body.model = $("#llm-anthropic-model").value;
  } else {
    body.preset = $("#llm-local-preset").value;
  }
  setStatus("Saving LLM…");
  try {
    const r = await api("/api/llm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    setStatus(r.message || "Saved", r.ok ? "ok" : "err");
    await reload();
  } catch (e) {
    setStatus(String(e.message || e), "err");
  }
});

$("#apps-apply").addEventListener("click", async () => {
  setStatus("Applying MIME defaults…");
  try {
    const r = await api("/api/defaults/apply", { method: "POST", body: "{}" });
    setStatus(r.message || "Applied", r.ok ? "ok" : "err");
  } catch (e) {
    setStatus(String(e.message || e), "err");
  }
});

async function wallpaper(body) {
  setStatus("Updating desktop…");
  try {
    const r = await api("/api/desktop/wallpaper", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    setStatus(r.message || "Updated", r.ok ? "ok" : "err");
    await reload();
  } catch (e) {
    setStatus(String(e.message || e), "err");
  }
}

$("#wall-set").addEventListener("click", () => wallpaper({ path: $("#wall-path").value }));
$("#wall-brand").addEventListener("click", () => wallpaper({ path: "" }));
$("#wall-solid").addEventListener("click", () => wallpaper({ solid_only: true }));

$("#tg-save").addEventListener("click", async () => {
  const body = {
    enabled: $("#tg-enabled").checked,
    allow_destructive: $("#tg-destructive").checked,
    allow_from: $("#tg-allow").value,
  };
  const tok = $("#tg-token").value.trim();
  if (tok) body.bot_token = tok;
  setStatus("Saving Telegram…");
  try {
    const r = await api("/api/telegram", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    setStatus(r.message || "Saved", r.ok ? "ok" : "err");
    await reload();
  } catch (e) {
    setStatus(String(e.message || e), "err");
  }
});

$("#deep-save").addEventListener("click", async () => {
  setStatus("Saving Deep Agent…");
  try {
    const r = await api("/api/deep_agent", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: $("#deep-enabled").checked }),
    });
    setStatus(r.message || "Saved", r.ok ? "ok" : "err");
    await reload();
  } catch (e) {
    setStatus(String(e.message || e), "err");
  }
});

reload().catch((e) => setStatus("Failed to load settings: " + e, "err"));
