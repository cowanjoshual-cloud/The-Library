/* Shared Simultaneous Multi-Provider Setup Dialog */
(function () {
  const DEFAULT_LIBRARIAN_MODEL = "gemini-4-hydrogen";

  const PROVIDER_DEFS = [
    { key: "nvidia", name: "NVIDIA NIM", tier: "Free developer credits", endpoint: "integrate.api.nvidia.com/v1", placeholder: "nvapi-..." },
    { key: "openrouter", name: "OpenRouter", tier: "Free :free model pool", endpoint: "openrouter.ai/api/v1", placeholder: "sk-or-..." },
    { key: "groq", name: "Groq", tier: "Fast free tier", endpoint: "api.groq.com/openai/v1", placeholder: "gsk_..." },
    { key: "cerebras", name: "Cerebras", tier: "High-speed free tier", endpoint: "api.cerebras.ai/v1", placeholder: "csk-..." },
    { key: "mistral", name: "Mistral", tier: "Free experiment tier", endpoint: "api.mistral.ai/v1", placeholder: "API key" },
    { key: "deepseek", name: "DeepSeek", tier: "Low-cost open weights", endpoint: "api.deepseek.com/v1", placeholder: "sk-..." },
    { key: "huggingface", name: "Hugging Face", tier: "Inference router quota", endpoint: "router.huggingface.co/v1", placeholder: "hf_..." },
    { key: "together", name: "Together AI", tier: "Free starter models", endpoint: "api.together.xyz/v1", placeholder: "API key" },
    { key: "sambanova", name: "SambaNova", tier: "Free developer tier", endpoint: "api.sambanova.ai/v1", placeholder: "API key" },
    { key: "nous", name: "Nous Portal", tier: "Hermes uncensored models", endpoint: "inference-api.nousresearch.com/v1", placeholder: "API key" },
  ];

  const ALL_KEY_NAMES = ["custom_token", ...PROVIDER_DEFS.map((p) => p.key)];

  const STATE = {
    status: null,
    discoveredModels: [],
    endpoints: [],
    scanning: false,
    saving: false,
    onCompleteCallbacks: [],
    mounted: false,
  };

  function esc(s) {
    return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  function ensureStylesheet() {
    if (!document.querySelector('link[href*="/desk/setup.css"]')) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = "/desk/setup.css?v=2";
      document.head.appendChild(link);
    }
  }

  function ensureDom() {
    if (STATE.mounted) return;
    ensureStylesheet();
    const wrap = document.createElement("div");
    wrap.id = "libSetupBackdrop";
    wrap.className = "lib-setup-backdrop";
    wrap.setAttribute("role", "dialog");
    wrap.setAttribute("aria-modal", "true");
    wrap.setAttribute("aria-labelledby", "libSetupTitle");

    const providerCardsHtml = PROVIDER_DEFS.map(
      (p) => `
      <div class="lib-provider-row" data-provider="${esc(p.key)}">
        <div class="lib-provider-top">
          <div>
            <div class="lib-provider-name">${esc(p.name)}</div>
            <div class="lib-provider-meta">${esc(p.tier)} · ${esc(p.endpoint)}</div>
          </div>
          <span class="lib-provider-state" id="provState_${esc(p.key)}">Not configured</span>
        </div>
        <input id="key_${esc(p.key)}" class="lib-setup-input" type="password" autocomplete="off" placeholder="${esc(p.placeholder)}"/>
      </div>`
    ).join("");

    wrap.innerHTML = `
      <div class="lib-setup-modal">
        <div class="lib-setup-head">
          <div>
            <div class="lib-setup-eyebrow">Connections &amp; Models</div>
            <h2 id="libSetupTitle">Setup</h2>
          </div>
          <button id="libSetupCloseX" type="button" class="lib-setup-btn secondary compact">Close</button>
        </div>

        <div class="lib-setup-body">
          <div class="lib-setup-card">
            <div class="lib-setup-grid2">
              <label class="lib-setup-label">
                <span>Your name</span>
                <input id="setupUserName" class="lib-setup-input" type="text" placeholder="Operator" autocomplete="name"/>
              </label>
              <label class="lib-setup-label">
                <span>Librarian primary model</span>
                <select id="setupLibrarianSelect" class="lib-setup-select"></select>
              </label>
            </div>
            <label class="lib-setup-label">
              <span>Custom model ID override (optional)</span>
              <input id="setupLibrarianModel" class="lib-setup-input" type="text" placeholder="e.g. nvidia:meta/llama-3.3-70b-instruct or local model id"/>
            </label>
          </div>

          <div class="lib-setup-card">
            <div class="lib-setup-card-head">
              <div>
                <div class="lib-setup-card-title">Google Gemini &amp; Smart Router</div>
                <div class="lib-setup-card-sub">Concierge uses Google free-tier models. Keys live only in server environment variables.</div>
              </div>
              <span id="setupGeminiState" class="lib-provider-state">Checking…</span>
            </div>
            <div id="setupRouterModels" style="display:flex;flex-direction:column;gap:8px;"></div>
          </div>

          <div class="lib-setup-card">
            <div class="lib-setup-card-head">
              <div>
                <div class="lib-setup-card-title">Local &amp; Self-Hosted Endpoint</div>
                <div class="lib-setup-card-sub">Connect Ollama, llama.cpp, vLLM, or any OpenAI-compatible LAN endpoint for The Librarian.</div>
              </div>
              <button id="setupScanBtn" type="button" class="lib-setup-btn secondary compact">Scan all connections</button>
            </div>
            <div class="lib-setup-grid2">
              <label class="lib-setup-label">
                <span>OpenAI-compatible base URL</span>
                <input id="setupCustomUrl" class="lib-setup-input" type="text" placeholder="http://127.0.0.1:8000/v1"/>
              </label>
              <label class="lib-setup-label">
                <span>Ollama URL</span>
                <input id="setupOllamaUrl" class="lib-setup-input" type="text" placeholder="http://127.0.0.1:11434"/>
              </label>
            </div>
            <label class="lib-setup-label">
              <span>Optional local bearer token</span>
              <input id="key_custom_token" class="lib-setup-input" type="password" autocomplete="off" placeholder="Leave blank if not required"/>
            </label>
            <div id="setupEndpointsBar" class="lib-setup-endpoints"></div>
          </div>

          <div class="lib-setup-card">
            <div class="lib-setup-card-head">
              <div>
                <div class="lib-setup-card-title">Cloud &amp; Free-Tier Providers (Simultaneous)</div>
                <div class="lib-setup-card-sub">Connect as many providers as you want at once. Keys are stored server-side and never sent back to the browser.</div>
              </div>
              <span id="setupActiveCount" class="lib-setup-card-sub">0 connected</span>
            </div>
            <div class="lib-provider-grid">
              ${providerCardsHtml}
            </div>
          </div>

          <div class="lib-setup-card" id="setupDiscoveredWrap">
            <div class="lib-setup-card-head">
              <div class="lib-setup-card-title">Available Models Across Connections</div>
              <span id="setupScanSummary" class="lib-setup-card-sub"></span>
            </div>
            <div id="setupDiscoveredList" class="lib-setup-list"></div>
          </div>

          <p id="setupErrorMsg" class="lib-setup-err" hidden></p>
        </div>

        <div class="lib-setup-foot">
          <span class="lib-setup-card-sub">All configured providers remain active simultaneously.</span>
          <div class="lib-setup-foot-right">
            <button id="setupCloseBtn" type="button" class="lib-setup-btn secondary">Cancel</button>
            <button id="setupFinishBtn" type="button" class="lib-setup-btn">Save Connections</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(wrap);
    STATE.mounted = true;

    wrap.querySelector("#libSetupCloseX").onclick = () => close();
    wrap.querySelector("#setupCloseBtn").onclick = () => close();
    wrap.querySelector("#setupScanBtn").onclick = () => runDiscovery();
    wrap.querySelector("#setupFinishBtn").onclick = () => submitSetup();
    wrap.querySelector("#setupLibrarianSelect").onchange = (e) => {
      if (e.target.value) wrap.querySelector("#setupLibrarianModel").value = e.target.value;
      renderDiscoveredModels();
    };
    wrap.addEventListener("click", (e) => {
      if (e.target === wrap) close();
    });
  }

  function collectKeys() {
    const keys = {};
    for (const k of ALL_KEY_NAMES) {
      const el = document.getElementById("key_" + k);
      if (el && el.value.trim()) keys[k] = el.value.trim();
    }
    return keys;
  }

  function applyStatusToUi(status) {
    STATE.status = status;
    const nameEl = document.getElementById("setupUserName");
    if (nameEl && !nameEl.value && status.userName) nameEl.value = status.userName;
    const customUrlEl = document.getElementById("setupCustomUrl");
    if (customUrlEl && !customUrlEl.value && status.customModelUrl) customUrlEl.value = status.customModelUrl;
    const ollamaEl = document.getElementById("setupOllamaUrl");
    if (ollamaEl && !ollamaEl.value && status.ollamaUrl) ollamaEl.value = status.ollamaUrl;
    const libEl = document.getElementById("setupLibrarianModel");
    if (libEl && status.librarianModel) libEl.value = status.librarianModel;

    const gemEl = document.getElementById("setupGeminiState");
    if (gemEl) {
      gemEl.textContent = status.geminiConfigured ? "Configured" : "Key not set in env";
      gemEl.dataset.ready = status.geminiConfigured ? "yes" : "no";
    }

    let count = status.geminiConfigured ? 1 : 0;
    const ks = status.keyStatus || {};
    for (const p of PROVIDER_DEFS) {
      const isSet = Boolean(ks[p.key]);
      if (isSet) count += 1;
      const badge = document.getElementById("provState_" + p.key);
      if (badge) {
        badge.textContent = isSet ? "Configured" : "Not configured";
        badge.dataset.ready = isSet ? "yes" : "no";
      }
      const inp = document.getElementById("key_" + p.key);
      if (inp && isSet && !inp.value) {
        inp.placeholder = "Stored on server (enter new key to replace)";
      }
    }
    if (status.customModelUrl) count += 1;
    const cntEl = document.getElementById("setupActiveCount");
    if (cntEl) cntEl.textContent = `${count} active connection${count === 1 ? "" : "s"}`;

    STATE.discoveredModels = Array.isArray(status.discoveredModels) ? status.discoveredModels : STATE.discoveredModels;
    renderRouterModels(status.router);
    populateLibrarianSelect();
    renderDiscoveredModels();
  }

  function renderRouterModels(routerSnap) {
    const box = document.getElementById("setupRouterModels");
    if (!box) return;
    const models = routerSnap?.models || [
      { id: "gemini-3.5-flash-lite", label: "Gemini 3.5 Flash-Lite", tiers: ["light"], rpmLimit: 30, rpdLimit: 1500, enabled: true },
      { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen", tiers: ["standard", "complex"], rpmLimit: 15, rpdLimit: 500, enabled: true },
      { id: "gemini-4-live", label: "Gemini 4 Live", tiers: ["voice", "standard"], rpmLimit: 15, rpdLimit: 250, enabled: true },
    ];
    box.innerHTML = models
      .map(
        (m) => `
      <div class="lib-setup-check-row">
        <label>
          <input type="checkbox" class="setup-router-chk" value="${esc(m.id)}" ${m.enabled !== false ? "checked" : ""}/>
          <span><strong>${esc(m.label || m.id)}</strong> <small style="color:#bcae92">(${esc(m.id)})</small></span>
        </label>
        <span class="lib-setup-card-sub">${esc((m.tiers || []).join(" / "))} · ${m.rpmLimit} RPM · ${m.rpdLimit} RPD</span>
      </div>`
      )
      .join("");
  }

  function populateLibrarianSelect() {
    const sel = document.getElementById("setupLibrarianSelect");
    const inp = document.getElementById("setupLibrarianModel");
    if (!sel || !inp) return;
    const current = inp.value.trim() || STATE.status?.librarianModel || DEFAULT_LIBRARIAN_MODEL;
    const seen = new Set();
    const opts = [];
    const addOpt = (id, label) => {
      if (!id || seen.has(id)) return;
      seen.add(id);
      opts.push({ id, label });
    };
    addOpt(DEFAULT_LIBRARIAN_MODEL, "Gemini 4 Hydrogen (Default)");
    addOpt("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite");
    addOpt("gemini-4-live", "Gemini 4 Live");
    for (const m of STATE.discoveredModels) {
      addOpt(m.id, `${m.label || m.id} · ${m.provider}`);
    }
    addOpt(current, current);
    sel.innerHTML = opts
      .map((o) => `<option value="${esc(o.id)}" ${o.id === current ? "selected" : ""}>${esc(o.label)}</option>`)
      .join("");
    if (!inp.value.trim()) inp.value = current;
  }

  function renderDiscoveredModels() {
    const epBar = document.getElementById("setupEndpointsBar");
    const list = document.getElementById("setupDiscoveredList");
    const sum = document.getElementById("setupScanSummary");
    const activeModel = (document.getElementById("setupLibrarianModel")?.value || "").trim();

    if (epBar) {
      epBar.innerHTML = STATE.endpoints.length
        ? STATE.endpoints
            .map(
              (ep) =>
                `<span>${esc(ep.name || ep.url)}: <strong>${ep.reachable ? "Reachable" : "Offline"}</strong></span>`
            )
            .join(" · ")
        : "<span>Click Scan all connections to verify endpoints and populate available models.</span>";
    }
    if (sum) sum.textContent = `${STATE.discoveredModels.length} model${STATE.discoveredModels.length === 1 ? "" : "s"}`;

    if (!list) return;
    if (!STATE.discoveredModels.length) {
      list.innerHTML = `<div class="lib-setup-model-row"><span class="lib-setup-model-meta">No discovered models yet. Add provider keys or a local URL, then scan.</span></div>`;
      return;
    }

    list.innerHTML = STATE.discoveredModels
      .map((m) => {
        const isSel = m.id === activeModel;
        const statusText = m.status === "reachable" ? "Ready" : m.status === "offline" ? "Offline" : "Configured";
        return `
        <div class="lib-setup-model-row ${isSel ? "selected" : ""}">
          <div class="lib-setup-model-info">
            <span class="lib-setup-model-name">${esc(m.id)}</span>
            <span class="lib-setup-model-meta">${esc(m.provider)} · ${esc(statusText)}${m.tier ? ` · ${esc(m.tier)}` : ""}</span>
          </div>
          <button type="button" class="lib-setup-btn compact ${isSel ? "" : "secondary"}" data-pick-librarian="${esc(m.id)}">
            ${isSel ? "Selected" : "Use for Librarian"}
          </button>
        </div>`;
      })
      .join("");

    list.querySelectorAll("[data-pick-librarian]").forEach((btn) => {
      btn.onclick = () => {
        const id = btn.getAttribute("data-pick-librarian");
        const inp = document.getElementById("setupLibrarianModel");
        const sel = document.getElementById("setupLibrarianSelect");
        if (inp) inp.value = id;
        populateLibrarianSelect();
        if (sel) sel.value = id;
        renderDiscoveredModels();
      };
    });
  }

  async function runDiscovery() {
    if (STATE.scanning) return;
    STATE.scanning = true;
    const scanBtn = document.getElementById("setupScanBtn");
    const errEl = document.getElementById("setupErrorMsg");
    if (scanBtn) {
      scanBtn.disabled = true;
      scanBtn.textContent = "Scanning…";
    }
    if (errEl) errEl.hidden = true;
    try {
      const resp = await fetch("/api/setup/discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          customModelUrl: (document.getElementById("setupCustomUrl")?.value || "").trim(),
          ollamaUrl: (document.getElementById("setupOllamaUrl")?.value || "").trim(),
          keys: collectKeys(),
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Discovery failed");
      STATE.endpoints = data.endpoints || [];
      STATE.discoveredModels = data.models || [];
      if (data.status) applyStatusToUi(data.status);
      else renderDiscoveredModels();
    } catch (err) {
      if (errEl) {
        errEl.textContent = err.message || "Could not scan connections.";
        errEl.hidden = false;
      }
    } finally {
      STATE.scanning = false;
      if (scanBtn) {
        scanBtn.disabled = false;
        scanBtn.textContent = "Scan all connections";
      }
    }
  }

  async function submitSetup() {
    if (STATE.saving) return;
    STATE.saving = true;
    const fin = document.getElementById("setupFinishBtn");
    const errEl = document.getElementById("setupErrorMsg");
    if (fin) {
      fin.disabled = true;
      fin.textContent = "Saving…";
    }
    if (errEl) errEl.hidden = true;
    try {
      const enabledRouterModels = Array.from(document.querySelectorAll(".setup-router-chk:checked")).map((c) => c.value);
      const resp = await fetch("/api/setup/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          userName: (document.getElementById("setupUserName")?.value || "").trim(),
          customModelUrl: (document.getElementById("setupCustomUrl")?.value || "").trim(),
          ollamaUrl: (document.getElementById("setupOllamaUrl")?.value || "").trim(),
          librarianModel: (document.getElementById("setupLibrarianModel")?.value || "").trim(),
          enabledRouterModels,
          keys: collectKeys(),
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Save failed");
      if (data.status) applyStatusToUi(data.status);
      // Clear plaintext inputs after saving server-side
      for (const k of ALL_KEY_NAMES) {
        const el = document.getElementById("key_" + k);
        if (el) el.value = "";
      }
      close();
      STATE.onCompleteCallbacks.forEach((fn) => {
        try { fn(data.status); } catch (_) {}
      });
    } catch (err) {
      if (errEl) {
        errEl.textContent = err.message || "Could not save connections.";
        errEl.hidden = false;
      }
    } finally {
      STATE.saving = false;
      if (fin) {
        fin.disabled = false;
        fin.textContent = "Save Connections";
      }
    }
  }

  async function open() {
    ensureDom();
    const wrap = document.getElementById("libSetupBackdrop");
    wrap.classList.add("on");
    try {
      const res = await fetch("/api/setup/status");
      if (res.ok) applyStatusToUi(await res.json());
    } catch (_) {}
  }

  function close() {
    const wrap = document.getElementById("libSetupBackdrop");
    if (wrap) wrap.classList.remove("on");
  }

  function init(opts = {}) {
    if (typeof opts.onComplete === "function") {
      STATE.onCompleteCallbacks.push(opts.onComplete);
    }
  }

  window.LibrarySetup = { init, open, close };
})();
