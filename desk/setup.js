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
            <div class="lib-setup-card-head">
              <div>
                <div class="lib-setup-card-title">Google Account &amp; Workspace Permissions</div>
                <div class="lib-setup-card-sub">Sign in with Google to pull your name and grant Gmail access (Concierge reads only; The Librarian asks before changing anything).</div>
              </div>
              <span id="setupGoogleBadge" class="lib-provider-state">Checking…</span>
            </div>
            <div class="lib-google-row">
              <div class="lib-google-identity" id="setupGoogleIdentity">
                <img id="setupGoogleAvatar" class="lib-google-avatar" alt="" hidden referrerpolicy="no-referrer"/>
                <div>
                  <div class="lib-google-name" id="setupGoogleName">Not signed in</div>
                  <div class="lib-google-email" id="setupGoogleEmail">Sign in with Google to link your profile and Gmail.</div>
                </div>
              </div>
              <div class="lib-google-actions" id="setupGoogleActions"></div>
            </div>
            <div class="lib-setup-grid2">
              <label class="lib-setup-label">
                <span>Your name (auto-filled from Google)</span>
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
                <div class="lib-setup-card-title">Google Gemini &amp; Secure Server Key Access</div>
                <div class="lib-setup-card-sub">Google Gemini API access is handled strictly server-side for both Concierge and The Librarian (never exposed to or entered in the browser).</div>
              </div>
              <div style="display:flex;align-items:center;gap:8px;">
                <span id="setupGeminiState" class="lib-provider-state">Checking…</span>
                <button id="setupVerifyGeminiBtn" type="button" class="lib-setup-btn secondary compact">Verify AI Studio Key</button>
              </div>
            </div>
            <div class="lib-setup-check-row">
              <span><strong>Concierge</strong> · Strictly read-only, defaults to Gemini 3.5 Flash-Lite (highest free quota)</span>
              <span id="setupConciergeGeminiState" class="lib-provider-state">Checking…</span>
            </div>
            <div class="lib-setup-check-row">
              <label>
                <input id="setupLibrarianFallback" type="checkbox" checked/>
                <span><strong>The Librarian</strong> · Use server-side Gemini (primary or automatic fallback if local/other models are offline)</span>
              </label>
              <span id="setupLibrarianGeminiState" class="lib-provider-state">Checking…</span>
            </div>
            <div id="setupGeminiVerifyMsg" class="lib-setup-card-sub" role="status" hidden></div>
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
    wrap.querySelector("#setupVerifyGeminiBtn").onclick = () => verifyGeminiConnection();
    wrap.querySelector("#setupUserName").oninput = (e) => {
      e.target.dataset.manualEdit = e.target.value.trim() ? "1" : "";
    };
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

  function renderGoogleAuthSection(authSnap) {
    const badge = document.getElementById("setupGoogleBadge");
    const nameEl = document.getElementById("setupGoogleName");
    const emailEl = document.getElementById("setupGoogleEmail");
    const avatarEl = document.getElementById("setupGoogleAvatar");
    const actionsEl = document.getElementById("setupGoogleActions");
    const userInput = document.getElementById("setupUserName");
    if (!actionsEl || !nameEl || !emailEl) return;

    const profileName = authSnap?.profile?.name || authSnap?.user?.displayName || STATE.status?.userName || "";
    const profileEmail = authSnap?.profile?.email || authSnap?.user?.email || STATE.status?.userEmail || "";
    const photoUrl = authSnap?.profile?.photoUrl || authSnap?.user?.photoURL || STATE.status?.googlePhotoUrl || "";

    if (userInput && authSnap?.profile?.name && userInput.dataset.manualEdit !== "1") {
      userInput.value = authSnap.profile.name;
    } else if (userInput && profileName && (!userInput.value || userInput.value === "Operator")) {
      userInput.value = profileName;
    }

    if (avatarEl) {
      if (photoUrl) {
        avatarEl.src = photoUrl;
        avatarEl.hidden = false;
      } else {
        avatarEl.hidden = true;
      }
    }

    actionsEl.replaceChildren();
    if (authSnap?.isCheckingAuth) {
      if (badge) {
        badge.textContent = "Checking…";
        badge.dataset.ready = "no";
      }
      nameEl.textContent = "Checking Google session…";
      emailEl.textContent = "";
      return;
    }

    if (authSnap?.user && authSnap?.hasToken) {
      if (badge) {
        badge.textContent = "Google & Gmail active";
        badge.dataset.ready = "yes";
      }
      nameEl.textContent = profileName || "Signed in";
      emailEl.textContent = profileEmail || "Google account connected";

      const syncBtn = document.createElement("button");
      syncBtn.type = "button";
      syncBtn.className = "lib-setup-btn secondary compact";
      syncBtn.textContent = "Refresh profile";
      syncBtn.onclick = async () => {
        syncBtn.disabled = true;
        syncBtn.textContent = "Syncing…";
        try {
          await window.LibraryGoogleAuth?.refreshProfile?.();
          const res = await fetch("/api/setup/status");
          if (res.ok) applyStatusToUi(await res.json());
        } finally {
          syncBtn.disabled = false;
          syncBtn.textContent = "Refresh profile";
        }
      };

      const outBtn = document.createElement("button");
      outBtn.type = "button";
      outBtn.className = "lib-setup-btn secondary compact";
      outBtn.textContent = "Sign out";
      outBtn.onclick = async () => {
        await window.LibraryGoogleAuth?.signOut?.();
        if (userInput && userInput.dataset.manualEdit !== "1") {
          userInput.value = "";
        }
        const res = await fetch("/api/setup/status").catch(() => null);
        if (res && res.ok) applyStatusToUi(await res.json());
      };
      actionsEl.append(syncBtn, outBtn);
    } else if (authSnap?.user && !authSnap?.hasToken) {
      if (badge) {
        badge.textContent = "Reconnect for Gmail";
        badge.dataset.ready = "no";
      }
      nameEl.textContent = profileName || "Google account linked";
      emailEl.textContent = authSnap.lastError || ((profileEmail ? profileEmail + " · " : "") + "Click to grant fresh Gmail session access.");
      if (window.LibraryGoogleAuth?.createSignInButton) {
        const gBtn = window.LibraryGoogleAuth.createSignInButton(authSnap.isSigningIn ? "Signing in…" : "Connect Gmail with Google");
        if (authSnap.isSigningIn) gBtn.disabled = true;
        actionsEl.appendChild(gBtn);
      }
      const outBtn = document.createElement("button");
      outBtn.type = "button";
      outBtn.className = "lib-setup-btn secondary compact";
      outBtn.textContent = "Sign out";
      outBtn.onclick = async () => {
        await window.LibraryGoogleAuth?.signOut?.();
        const res = await fetch("/api/setup/status").catch(() => null);
        if (res && res.ok) applyStatusToUi(await res.json());
      };
      actionsEl.appendChild(outBtn);
    } else {
      if (badge) {
        badge.textContent = profileEmail ? "Session signed out" : "Not signed in";
        badge.dataset.ready = "no";
      }
      nameEl.textContent = profileName || "Sign in with your Google Account";
      emailEl.textContent = authSnap?.lastError || "Pulls your account profile and enables Concierge / Librarian Gmail access.";
      if (window.LibraryGoogleAuth?.createSignInButton) {
        const gBtn = window.LibraryGoogleAuth.createSignInButton(authSnap?.isSigningIn ? "Signing in…" : "Sign in with Google");
        if (authSnap?.isSigningIn) gBtn.disabled = true;
        actionsEl.appendChild(gBtn);
      }
    }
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
    const libFallbackEl = document.getElementById("setupLibrarianFallback");
    if (libFallbackEl && typeof status.librarianFallbackGemini === "boolean") {
      libFallbackEl.checked = status.librarianFallbackGemini;
    }

    const gemEl = document.getElementById("setupGeminiState");
    if (gemEl) {
      gemEl.textContent = status.geminiConfigured ? "Ready (AI Studio server env)" : "Pending AI Studio key";
      gemEl.dataset.ready = status.geminiConfigured ? "yes" : "no";
    }
    const conGemEl = document.getElementById("setupConciergeGeminiState");
    if (conGemEl) {
      conGemEl.textContent = status.conciergeGeminiReady ? "Active · server env" : "Missing server key";
      conGemEl.dataset.ready = status.conciergeGeminiReady ? "yes" : "no";
    }
    const libGemEl = document.getElementById("setupLibrarianGeminiState");
    if (libGemEl) {
      libGemEl.textContent = status.librarianGeminiReady
        ? "Ready · server env"
        : status.geminiConfigured
        ? "Disabled (fallback off)"
        : "Missing server key";
      libGemEl.dataset.ready = status.librarianGeminiReady ? "yes" : "no";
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
    if (window.LibraryGoogleAuth?.getState) {
      renderGoogleAuthSection(window.LibraryGoogleAuth.getState());
    }
  }

  function renderRouterModels(routerSnap) {
    const box = document.getElementById("setupRouterModels");
    if (!box) return;
    const models = routerSnap?.models || [
      { id: "gemini-3.5-flash-lite", label: "Gemini 3.5 Flash-Lite (Concierge Default)", tier: "light", rpmLimit: 30, rpdLimit: 1500, enabled: true },
      { id: "gemini-helium", label: "Gemini Helium (Balanced Step-Up)", tier: "standard", rpmLimit: 15, rpdLimit: 1000, enabled: true },
      { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen (Deep Reasoning)", tier: "complex", rpmLimit: 15, rpdLimit: 500, enabled: true },
      { id: "gemini-4-live", label: "Gemini 4 Live (Voice)", tier: "voice", rpmLimit: 15, rpdLimit: 250, enabled: true },
    ];
    box.innerHTML = models
      .map(
        (m) => `
      <div class="lib-setup-check-row">
        <label>
          <input type="checkbox" class="setup-router-chk" value="${esc(m.id)}" ${m.enabled !== false ? "checked" : ""}/>
          <span><strong>${esc(m.label || m.id)}</strong> <small style="color:#bcae92">(${esc(m.id)})</small></span>
        </label>
        <span class="lib-setup-card-sub">${esc(m.tier || "")} · ${m.rpmLimit} RPM · ${m.rpdLimit} RPD</span>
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
    addOpt("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite (Highest Free Quota)");
    addOpt("gemini-helium", "Gemini Helium (Balanced)");
    addOpt(DEFAULT_LIBRARIAN_MODEL, "Gemini 4 Hydrogen (Librarian Default)");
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

  async function verifyGeminiConnection() {
    const btn = document.getElementById("setupVerifyGeminiBtn");
    const msgEl = document.getElementById("setupGeminiVerifyMsg");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Verifying…";
    }
    if (msgEl) {
      msgEl.hidden = false;
      msgEl.textContent = "Checking server-side GEMINI_API_KEY…";
      msgEl.style.color = "#bcae92";
    }
    try {
      const resp = await fetch("/api/setup/verify-gemini", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (msgEl) {
        msgEl.textContent = data.message || (resp.ok ? "Verified." : "Verification failed.");
        msgEl.style.color = data.verified ? "#b8dfb0" : "#f1a094";
      }
      const stRes = await fetch("/api/setup/status").catch(() => null);
      if (stRes && stRes.ok) applyStatusToUi(await stRes.json());
    } catch (err) {
      if (msgEl) {
        msgEl.hidden = false;
        msgEl.textContent = err?.message || "Could not verify server-side Gemini key.";
        msgEl.style.color = "#f1a094";
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Verify AI Studio Key";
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
      const authState = window.LibraryGoogleAuth?.getState?.();
      const librarianFallbackGemini = Boolean(document.getElementById("setupLibrarianFallback")?.checked);
      const resp = await fetch("/api/setup/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          userName: (document.getElementById("setupUserName")?.value || "").trim(),
          userEmail: authState?.profile?.email || authState?.user?.email || STATE.status?.userEmail || "",
          googlePhotoUrl: authState?.profile?.photoUrl || authState?.user?.photoURL || STATE.status?.googlePhotoUrl || "",
          customModelUrl: (document.getElementById("setupCustomUrl")?.value || "").trim(),
          ollamaUrl: (document.getElementById("setupOllamaUrl")?.value || "").trim(),
          librarianModel: (document.getElementById("setupLibrarianModel")?.value || "").trim(),
          librarianFallbackGemini,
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
    if (window.LibraryGoogleAuth?.init) {
      window.LibraryGoogleAuth.init().then((snap) => renderGoogleAuthSection(snap)).catch(() => {});
    }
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
    if (window.LibraryGoogleAuth?.onChange) {
      window.LibraryGoogleAuth.onChange((snap) => {
        if (STATE.mounted) renderGoogleAuthSection(snap);
      });
    }
  }

  window.LibrarySetup = { init, open, close };
})();
