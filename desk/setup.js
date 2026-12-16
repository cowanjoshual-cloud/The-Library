/* Shared First-Run Welcome & Served-LLM Setup Wizard */
(function () {
  const DEFAULT_LIBRARIAN_MODEL = "unsloth/Qwen3.5-35B-A3B-UD-Q4_K_XL";
  const STATE = {
    step: 1,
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
      link.href = "/desk/setup.css";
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
    wrap.innerHTML = `
      <div class="lib-setup-modal">
        <div class="lib-setup-head">
          <div>
            <div class="lib-setup-eyebrow">THE LIBRARY · FIRST-RUN SETUP</div>
            <h2 id="libSetupTitle">Welcome to The Library</h2>
          </div>
          <div style="display:flex;align-items:center;gap:12px;">
            <span id="libSetupStepLabel" class="lib-setup-step-meta">Step 1 of 2</span>
            <button id="libSetupCloseX" type="button" class="lib-setup-btn secondary compact" hidden>Close</button>
          </div>
        </div>

        <div class="lib-setup-body">
          <!-- Step 1: Operator Name -->
          <div id="libSetupStep1">
            <p class="lib-setup-lead">
              Before opening the stacks, tell Jarvis and The Librarian what to call you. Next, we will scan for served LLMs (such as Unsloth UD-Q4_K_XL on P920, Ollama, and Google Gemini free-tier models) so you can configure your assistants.
            </p>
            <div class="lib-setup-card" style="margin-top:14px;">
              <label class="lib-setup-label">
                <span>YOUR NAME</span>
                <input id="setupUserName" class="lib-setup-input" type="text" placeholder="Your name (e.g. Josh)" autocomplete="name"/>
              </label>
            </div>
          </div>

          <!-- Step 2: Served LLM Scan, Model Selection, Router & Provider Keys -->
          <div id="libSetupStep2" hidden>
            <div class="lib-setup-card">
              <div class="lib-setup-card-head">
                <div>
                  <div class="lib-setup-card-title">DISCOVERED SERVED LLMs</div>
                  <div class="lib-setup-card-sub" id="setupScanSummary">Scanning P920 Unsloth, Ollama, and free-tier pools…</div>
                </div>
                <button id="setupScanBtn" type="button" class="lib-setup-btn secondary compact">Scan Served LLMs</button>
              </div>
              <div id="setupEndpointsBar" class="lib-setup-endpoints"></div>
              <div id="setupDiscoveredList" class="lib-setup-list"></div>
            </div>

            <div class="lib-setup-card">
              <div class="lib-setup-card-head">
                <div>
                  <div class="lib-setup-card-title">THE LIBRARIAN · WORKROOM & CODE VERIFIER</div>
                  <div class="lib-setup-card-sub">Separate model from Jarvis; verifies all Jarvis code proposals before they go live.</div>
                </div>
              </div>
              <div class="lib-setup-grid2">
                <label class="lib-setup-label">
                  <span>PICK LIBRARIAN MODEL</span>
                  <select id="setupLibrarianSelect" class="lib-setup-select"></select>
                </label>
                <label class="lib-setup-label">
                  <span>CUSTOM / OVERRIDE MODEL ID</span>
                  <input id="setupLibrarianModel" class="lib-setup-input" type="text" placeholder="${DEFAULT_LIBRARIAN_MODEL}"/>
                </label>
              </div>
              <div class="lib-setup-grid2">
                <label class="lib-setup-label">
                  <span>P920 UNSLOTH ENDPOINT URL</span>
                  <input id="setupP920Url" class="lib-setup-input" type="url" placeholder="http://127.0.0.1:8888/v1"/>
                </label>
                <label class="lib-setup-label">
                  <span>OLLAMA ENDPOINT URL</span>
                  <input id="setupOllamaUrl" class="lib-setup-input" type="url" placeholder="http://127.0.0.1:11434"/>
                </label>
              </div>
              <div class="lib-setup-check-row">
                <label>
                  <input id="setupLibFallback" type="checkbox" checked/>
                  <span>Fall back to Gemini if P920 local endpoint is unreachable</span>
                </label>
              </div>
            </div>

            <div class="lib-setup-card">
              <div class="lib-setup-card-head">
                <div>
                  <div class="lib-setup-card-title">JARVIS · GOOGLE FREE-TIER SMART ROUTER</div>
                  <div class="lib-setup-card-sub">Rotates across Google free models by difficulty and RPM/RPD quota.</div>
                </div>
                <span id="setupGeminiState" class="lib-setup-card-sub">Checking server environment…</span>
              </div>
              <div id="setupRouterModels" style="display:flex;flex-direction:column;gap:8px;"></div>
            </div>

            <details class="lib-setup-card lib-setup-details">
              <summary>Optional Local & Third-Party Provider Keys (stored server-side only)</summary>
              <div class="lib-setup-grid2" style="margin-top:10px;">
                <label class="lib-setup-label">
                  <span>P920 UNSLOTH BEARER TOKEN</span>
                  <input id="key_unsloth_token" class="lib-setup-input" type="password" autocomplete="off" placeholder="Optional token"/>
                </label>
                <label class="lib-setup-label">
                  <span>OPENROUTER API KEY</span>
                  <input id="key_openrouter" class="lib-setup-input" type="password" autocomplete="off" placeholder="sk-or-..."/>
                </label>
                <label class="lib-setup-label">
                  <span>GROQ API KEY</span>
                  <input id="key_groq" class="lib-setup-input" type="password" autocomplete="off" placeholder="gsk_..."/>
                </label>
                <label class="lib-setup-label">
                  <span>CEREBRAS API KEY</span>
                  <input id="key_cerebras" class="lib-setup-input" type="password" autocomplete="off" placeholder="csk-..."/>
                </label>
                <label class="lib-setup-label">
                  <span>MISTRAL API KEY</span>
                  <input id="key_mistral" class="lib-setup-input" type="password" autocomplete="off" placeholder="Optional"/>
                </label>
                <label class="lib-setup-label">
                  <span>NOUS / HERMES API KEY</span>
                  <input id="key_nous" class="lib-setup-input" type="password" autocomplete="off" placeholder="Optional"/>
                </label>
              </div>
            </details>

            <p id="setupErrorMsg" class="lib-setup-err" hidden></p>
          </div>
        </div>

        <div class="lib-setup-foot">
          <button id="setupBackBtn" type="button" class="lib-setup-btn secondary" hidden>← Back</button>
          <div class="lib-setup-foot-right">
            <button id="setupNextBtn" type="button" class="lib-setup-btn">Continue →</button>
            <button id="setupFinishBtn" type="button" class="lib-setup-btn" hidden>Finish & Enter Library</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(wrap);
    STATE.mounted = true;

    wrap.querySelector("#libSetupCloseX").onclick = () => close();
    wrap.querySelector("#setupBackBtn").onclick = () => showStep(1);
    wrap.querySelector("#setupNextBtn").onclick = () => {
      showStep(2);
      runDiscovery();
    };
    wrap.querySelector("#setupScanBtn").onclick = () => runDiscovery();
    wrap.querySelector("#setupFinishBtn").onclick = () => submitSetup();
    wrap.querySelector("#setupLibrarianSelect").onchange = (e) => {
      if (e.target.value) wrap.querySelector("#setupLibrarianModel").value = e.target.value;
      renderDiscoveredModels();
    };
    wrap.querySelector("#setupUserName").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        showStep(2);
        runDiscovery();
      }
    });
  }

  function showStep(n) {
    STATE.step = n;
    const s1 = document.getElementById("libSetupStep1");
    const s2 = document.getElementById("libSetupStep2");
    const back = document.getElementById("setupBackBtn");
    const next = document.getElementById("setupNextBtn");
    const fin = document.getElementById("setupFinishBtn");
    const lbl = document.getElementById("libSetupStepLabel");
    if (s1) s1.hidden = n !== 1;
    if (s2) s2.hidden = n !== 2;
    if (back) back.hidden = n !== 2;
    if (next) next.hidden = n !== 1;
    if (fin) fin.hidden = n !== 2;
    if (lbl) lbl.textContent = `Step ${n} of 2`;
    if (n === 1) {
      setTimeout(() => document.getElementById("setupUserName")?.focus(), 40);
    }
  }

  function collectKeys() {
    const keys = {};
    for (const k of ["unsloth_token", "openrouter", "groq", "cerebras", "mistral", "nous"]) {
      const el = document.getElementById("key_" + k);
      if (el && el.value.trim()) keys[k] = el.value.trim();
    }
    return keys;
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
          <span><strong>${esc(m.label || m.id)}</strong> (${esc(m.id)})</span>
        </label>
        <span class="lib-setup-card-sub">${esc((m.tiers || []).join("/"))} · ${m.rpmLimit} RPM · ${m.rpdLimit} RPD</span>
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
    addOpt(DEFAULT_LIBRARIAN_MODEL, `P920 Unsloth UD-Q4_K_XL (${DEFAULT_LIBRARIAN_MODEL})`);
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
    const activeModel = (document.getElementById("setupLibrarianModel")?.value || "").trim();

    if (epBar) {
      epBar.innerHTML = STATE.endpoints.length
        ? STATE.endpoints
            .map(
              (ep) =>
                `<span>${esc(ep.name)}: <strong>${ep.reachable ? "Reachable" : "Offline"}</strong> (${ep.count ?? 0} model${(ep.count ?? 0) === 1 ? "" : "s"})</span>`
            )
            .join(" · ")
        : "<span>Ready to scan local and cloud endpoints.</span>";
    }

    if (!list) return;
    if (!STATE.discoveredModels.length) {
      list.innerHTML = `<div class="lib-setup-model-row"><span class="lib-setup-model-meta">No served models discovered yet. Click Scan Served LLMs or enter a custom model ID below.</span></div>`;
      return;
    }

    list.innerHTML = STATE.discoveredModels
      .map((m) => {
        const isSel = m.id === activeModel;
        const statusText = m.status === "reachable" ? "Served / Ready" : m.status === "offline" ? "Offline (Configured)" : "Configured";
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
    const sum = document.getElementById("setupScanSummary");
    const errEl = document.getElementById("setupErrorMsg");
    if (errEl) errEl.hidden = true;
    if (scanBtn) {
      scanBtn.disabled = true;
      scanBtn.textContent = "Scanning…";
    }
    if (sum) sum.textContent = "Scanning P920 Unsloth, local OpenAI servers, Ollama, and Google Gemini free router…";
    try {
      const p920Url = document.getElementById("setupP920Url")?.value.trim();
      const ollamaUrl = document.getElementById("setupOllamaUrl")?.value.trim();
      const r = await fetch("/api/setup/discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          p920UnslothUrl: p920Url || undefined,
          ollamaUrl: ollamaUrl || undefined,
          keys: collectKeys(),
        }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || "Discovery failed");
      STATE.discoveredModels = d.models || [];
      STATE.endpoints = d.endpoints || [];
      if (d.status) applyStatusToForm(d.status, false);
      const reachableCount = STATE.endpoints.filter((e) => e.reachable).length;
      if (sum) sum.textContent = `${STATE.discoveredModels.length} models listed across ${reachableCount} reachable endpoint(s).`;
      populateLibrarianSelect();
      renderDiscoveredModels();
    } catch (e) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = e.message || "Scan failed.";
      }
      if (sum) sum.textContent = "Scan completed with warnings.";
    } finally {
      STATE.scanning = false;
      if (scanBtn) {
        scanBtn.disabled = false;
        scanBtn.textContent = "Scan Served LLMs";
      }
    }
  }

  function applyStatusToForm(st, overwriteInputs = true) {
    STATE.status = st;
    if (!st) return;
    if (overwriteInputs) {
      const u = document.getElementById("setupUserName");
      const lm = document.getElementById("setupLibrarianModel");
      const p9 = document.getElementById("setupP920Url");
      const ol = document.getElementById("setupOllamaUrl");
      const fb = document.getElementById("setupLibFallback");
      if (u && st.userName) u.value = st.userName;
      if (lm) lm.value = st.librarianModel || DEFAULT_LIBRARIAN_MODEL;
      if (p9) p9.value = st.p920UnslothUrl || "http://127.0.0.1:8888/v1";
      if (ol) ol.value = st.ollamaUrl || "http://127.0.0.1:11434";
      if (fb) fb.checked = st.librarianFallbackGemini !== false;
    }
    const gemEl = document.getElementById("setupGeminiState");
    if (gemEl) {
      gemEl.textContent = st.geminiConfigured
        ? "Google Gemini key configured on server"
        : "Server Gemini key not set (deterministic local router active)";
    }
    if (st.keyStatus) {
      for (const [k, isSet] of Object.entries(st.keyStatus)) {
        const el = document.getElementById("key_" + k);
        if (el && isSet) el.placeholder = "Configured on server (leave blank to keep)";
      }
    }
    if (Array.isArray(st.discoveredModels) && st.discoveredModels.length && !STATE.discoveredModels.length) {
      STATE.discoveredModels = st.discoveredModels;
    }
    renderRouterModels(st.router);
    populateLibrarianSelect();
    renderDiscoveredModels();
    const closeX = document.getElementById("libSetupCloseX");
    if (closeX) closeX.hidden = !st.setupCompleted;
  }

  async function submitSetup() {
    if (STATE.saving) return;
    STATE.saving = true;
    const fin = document.getElementById("setupFinishBtn");
    const errEl = document.getElementById("setupErrorMsg");
    if (errEl) errEl.hidden = true;
    if (fin) {
      fin.disabled = true;
      fin.textContent = "Saving…";
    }
    try {
      const userName = document.getElementById("setupUserName")?.value.trim() || "Josh";
      const librarianModel = document.getElementById("setupLibrarianModel")?.value.trim() || DEFAULT_LIBRARIAN_MODEL;
      const p920UnslothUrl = document.getElementById("setupP920Url")?.value.trim() || "http://127.0.0.1:8888/v1";
      const ollamaUrl = document.getElementById("setupOllamaUrl")?.value.trim() || "http://127.0.0.1:11434";
      const librarianFallbackGemini = Boolean(document.getElementById("setupLibFallback")?.checked);
      const enabledRouterModels = Array.from(document.querySelectorAll(".setup-router-chk"))
        .filter((c) => c.checked)
        .map((c) => c.value);

      const r = await fetch("/api/setup/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          userName,
          librarianModel,
          p920UnslothUrl,
          ollamaUrl,
          librarianFallbackGemini,
          enabledRouterModels,
          keys: collectKeys(),
        }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || "Could not complete setup");
      STATE.status = d.status;
      close();
      for (const cb of STATE.onCompleteCallbacks) {
        try { cb(d.status); } catch {}
      }
    } catch (e) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = e.message || "Failed to save setup.";
      }
    } finally {
      STATE.saving = false;
      if (fin) {
        fin.disabled = false;
        fin.textContent = "Finish & Enter Library";
      }
    }
  }

  function open(step = 1) {
    ensureDom();
    if (STATE.status) applyStatusToForm(STATE.status, true);
    showStep(step);
    if (step === 2) runDiscovery();
    const bd = document.getElementById("libSetupBackdrop");
    if (bd) bd.classList.add("on");
  }

  function close() {
    const bd = document.getElementById("libSetupBackdrop");
    if (bd) bd.classList.remove("on");
  }

  async function init(options = {}) {
    ensureDom();
    if (typeof options.onComplete === "function") {
      STATE.onCompleteCallbacks.push(options.onComplete);
    }
    try {
      const r = await fetch("/api/setup/status");
      if (r.ok) {
        const st = await r.json();
        applyStatusToForm(st, true);
        if (!st.setupCompleted && options.autoOpen !== false) {
          open(1);
        }
        return st;
      }
    } catch {
      // ignore offline
    }
    return null;
  }

  window.LibrarySetup = {
    init,
    open,
    close,
    getStatus: () => STATE.status,
    onComplete: (cb) => {
      if (typeof cb === "function") STATE.onCompleteCallbacks.push(cb);
    },
  };
})();
