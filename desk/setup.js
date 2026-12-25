/* Shared Simultaneous Multi-Provider Setup Dialog & Guided First-Run Wizard */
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
    viewMode: "full", // "onboarding" | "full"
    onboardingStep: 1, // 1: Google SSO, 2: Host Model Scan
    selectedLocalModel: "",
  };

  function esc(s) {
    return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  function ensureStylesheet() {
    if (!document.querySelector('link[href*="/desk/setup.css"]')) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = "/desk/setup.css?v=4";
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
            <div class="lib-setup-eyebrow" id="libSetupEyebrow">Connections &amp; Models</div>
            <h2 id="libSetupTitle">Setup</h2>
          </div>
          <div style="display:flex;align-items:center;gap:10px;">
            <button id="libSetupModeToggle" type="button" class="lib-setup-btn secondary compact">First-Run Wizard</button>
            <button id="libSetupCloseX" type="button" class="lib-setup-btn secondary compact">Close</button>
          </div>
        </div>

        <div class="lib-setup-body">
          <!-- ONBOARDING VIEW -->
          <div id="libOnboardingView" class="lib-onboarding-container" hidden>
            <div class="lib-onboarding-hero">
              <span class="lib-onboarding-step-tag" id="onboardingStepTag">Step 1 of 2: Single Sign-On</span>
              <h2 id="onboardingHeroTitle">Welcome to The Library</h2>
              <p id="onboardingHeroSub">Sign in with your Google account to authorize your Concierge, secure read-only Gmail access, and link your operator profile.</p>
            </div>

            <!-- STEP 1: Single Sign-On -->
            <div id="onboardingStep1" class="lib-onboarding-card centered">
              <div id="onboardingGsiWrapper" style="display:flex;flex-direction:column;align-items:center;gap:12px;width:100%;"></div>
              <p id="onboardingAuthErr" class="lib-setup-err" hidden></p>
              <div id="onboardingGoogleHelp" style="width:100%;" hidden></div>
              <div class="lib-onboarding-actions">
                <button type="button" class="lib-link-btn" id="onboardingGuestBtn">Continue as local guest without Google</button>
              </div>
            </div>

            <!-- STEP 2: Host Model Scanner -->
            <div id="onboardingStep2" class="lib-onboarding-card" hidden>
              <!-- State A: Scanning -->
              <div id="onboardingScanningState" class="lib-scanner-box">
                <div class="lib-scanner-pulse"></div>
                <div class="lib-scanner-title">Scanning Host Computer for AI Servers…</div>
                <div class="lib-scanner-sub">Probing localhost for running instances of Ollama (port 11434), LM Studio (port 1234), and local OpenAI endpoints.</div>
              </div>

              <!-- State B: Local Models Found -->
              <div id="onboardingLocalFoundState" hidden>
                <div class="lib-setup-eyebrow" style="color:#b8dfb0">Host AI Servers Detected</div>
                <h3 style="margin:4px 0 6px;font-family:'Cinzel',Georgia,serif;font-size:17px;color:#f7ecd2;" id="onboardingLocalFoundTitle">Found local models on host</h3>
                <p class="lib-setup-card-sub" style="margin-bottom:12px;">Select which local model The Librarian should use for reasoning, coding, and library modification:</p>
                <div id="onboardingLocalList" class="lib-local-model-list"></div>
                <div style="margin-top:14px;display:flex;flex-direction:column;gap:10px;">
                  <label class="lib-setup-check-row">
                    <label>
                      <input type="checkbox" id="onboardingLocalFallbackCheck" checked/>
                      <span>Keep Google Gemini active as automatic fallback if local server is paused</span>
                    </label>
                  </label>
                  <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;margin-top:6px;">
                    <button type="button" class="lib-setup-btn" id="onboardingSaveLocalBtn">Set Librarian &amp; Enter The Library</button>
                    <button type="button" class="lib-link-btn" id="onboardingPreferGoogleBtn">Or use Google Gemini for The Librarian instead</button>
                  </div>
                </div>
              </div>

              <!-- State C: No Local Models Found -->
              <div id="onboardingNoLocalState" hidden>
                <div style="text-align:center;padding:12px 10px 16px;">
                  <div class="lib-setup-eyebrow" style="color:#e2c074">No Local AI Servers Detected</div>
                  <h3 style="margin:4px 0 8px;font-family:'Cinzel',Georgia,serif;font-size:18px;color:#f7ecd2;">No local AI servers found running on this computer</h3>
                  <p class="lib-setup-card-sub" style="max-width:560px;margin:0 auto 18px;line-height:1.5;">
                    Neither Ollama nor LM Studio responded on localhost (ports 11434, 1234, 8000). The Librarian needs an AI model to operate. How would you like to configure it?
                  </p>
                  <div class="lib-choice-grid">
                    <div class="lib-choice-card recommended">
                      <div>
                        <div class="lib-choice-badge">Recommended · Zero Setup</div>
                        <div class="lib-choice-title">Use Google for The Librarian</div>
                        <div class="lib-choice-desc">Runs Gemini 4 Hydrogen server-side for deep reasoning and live code modification, backed by free Gemini 3.5 Flash-Lite quota. Zero local GPU load.</div>
                      </div>
                      <button type="button" class="lib-setup-btn" id="onboardingPickGoogleLibrarianBtn">Use Google for Librarian &amp; Finish</button>
                    </div>

                    <div class="lib-choice-card">
                      <div>
                        <div class="lib-choice-badge">Manual Endpoints or Keys</div>
                        <div class="lib-choice-title">Manual Configuration</div>
                        <div class="lib-choice-desc">Enter custom host port/LAN URL (e.g. custom Ollama port, LM Studio LAN IP) or cloud API keys (NVIDIA, Groq, OpenRouter, Cerebras, etc.).</div>
                      </div>
                      <button type="button" class="lib-setup-btn secondary" id="onboardingOpenManualBtn">Configure Manually</button>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- FULL SETUP MANAGEMENT VIEW -->
          <div id="libFullSetupView" style="display:flex;flex-direction:column;gap:16px;">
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
                  <div class="lib-setup-card-sub">Connect Ollama, LM Studio, llama.cpp, vLLM, or any OpenAI-compatible LAN endpoint for The Librarian.</div>
                </div>
                <button id="setupScanBtn" type="button" class="lib-setup-btn secondary compact">Scan host connections</button>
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

            <div class="lib-setup-card" id="setupGgufWrap" hidden>
              <div class="lib-setup-card-head">
                <div>
                  <div class="lib-setup-card-title">Local Model Files Found on Disk</div>
                  <div class="lib-setup-card-sub">GGUF files were found on this machine. Pick one to serve locally, or keep using your cloud keys.</div>
                </div>
              </div>
              <div id="setupGgufList" class="lib-setup-list"></div>
              <div id="setupGgufMsg" class="lib-setup-card-sub" style="margin-top:8px;" hidden></div>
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
        </div>

        <div class="lib-setup-foot" id="libSetupFoot">
          <span class="lib-setup-card-sub" id="libSetupFootNote">All configured providers remain active simultaneously.</span>
          <div class="lib-setup-foot-right">
            <button id="setupCloseBtn" type="button" class="lib-setup-btn secondary">Close</button>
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
    wrap.querySelector("#libSetupModeToggle").onclick = () => {
      close();
      if (window.LibraryPortal?.open) {
        window.LibraryPortal.open();
      } else {
        toggleViewMode();
      }
    };
    wrap.querySelector("#onboardingGuestBtn").onclick = () => advanceToHostScan();
    wrap.querySelector("#onboardingOpenManualBtn").onclick = () => setViewMode("full");
    wrap.querySelector("#onboardingPreferGoogleBtn").onclick = () => chooseGoogleForLibrarian();
    wrap.querySelector("#onboardingPickGoogleLibrarianBtn").onclick = () => chooseGoogleForLibrarian();
    wrap.querySelector("#onboardingSaveLocalBtn").onclick = () => chooseLocalForLibrarian();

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

  function toggleViewMode() {
    setViewMode(STATE.viewMode === "onboarding" ? "full" : "onboarding");
  }

  function setViewMode(mode) {
    STATE.viewMode = mode;
    const onbView = document.getElementById("libOnboardingView");
    const fullView = document.getElementById("libFullSetupView");
    const toggleBtn = document.getElementById("libSetupModeToggle");
    const foot = document.getElementById("libSetupFoot");
    const eyebrow = document.getElementById("libSetupEyebrow");
    const title = document.getElementById("libSetupTitle");

    if (mode === "onboarding") {
      if (onbView) onbView.hidden = false;
      if (fullView) fullView.hidden = true;
      if (toggleBtn) toggleBtn.textContent = "Manual Settings";
      if (foot) foot.hidden = true;
      if (eyebrow) eyebrow.textContent = STATE.onboardingStep === 1 ? "Initial Setup · Step 1 of 2" : "Host Discovery · Step 2 of 2";
      if (title) title.textContent = "Welcome to The Library";
      renderOnboardingView();
    } else {
      if (onbView) onbView.hidden = true;
      if (fullView) fullView.hidden = false;
      if (toggleBtn) toggleBtn.textContent = "First-Run Wizard";
      if (foot) foot.hidden = false;
      if (eyebrow) eyebrow.textContent = "Connections & Models";
      if (title) title.textContent = "The Library · Setup & Model Assignment";
      if (window.LibraryGoogleAuth?.getState) {
        renderGoogleAuthSection(window.LibraryGoogleAuth.getState());
      }
    }
  }

  function renderOnboardingView() {
    const authSnap = window.LibraryGoogleAuth?.getState?.() || null;
    const step1El = document.getElementById("onboardingStep1");
    const step2El = document.getElementById("onboardingStep2");
    const stepTag = document.getElementById("onboardingStepTag");
    const heroTitle = document.getElementById("onboardingHeroTitle");
    const heroSub = document.getElementById("onboardingHeroSub");
    const eyebrow = document.getElementById("libSetupEyebrow");

    if (STATE.onboardingStep === 1) {
      if (step1El) step1El.hidden = false;
      if (step2El) step2El.hidden = true;
      if (stepTag) stepTag.textContent = "Step 1 of 2: Single Sign-On";
      if (eyebrow) eyebrow.textContent = "Initial Setup · Step 1 of 2";
      if (heroTitle) heroTitle.textContent = "Welcome to The Library";
      if (heroSub) heroSub.textContent = "Sign in with your Google account to authorize your Concierge, secure read-only Gmail access, and link your operator profile.";
      renderOnboardingStep1(authSnap);
    } else {
      if (step1El) step1El.hidden = true;
      if (step2El) step2El.hidden = false;
      if (stepTag) stepTag.textContent = "Step 2 of 2: Host Model Scan";
      if (eyebrow) eyebrow.textContent = "Host Discovery · Step 2 of 2";
      if (heroTitle) heroTitle.textContent = "Scanning Host for AI Models";
      if (heroSub) heroSub.textContent = "Checking for local running servers (Ollama, LM Studio) to power The Librarian on this computer.";
      renderOnboardingStep2();
    }
  }

  function renderOnboardingStep1(authSnap) {
    const wrap = document.getElementById("onboardingGsiWrapper");
    const errEl = document.getElementById("onboardingAuthErr");
    if (!wrap) return;
    wrap.replaceChildren();

    if (errEl) {
      if (authSnap?.lastError) {
        errEl.textContent = authSnap.lastError;
        errEl.hidden = false;
      } else {
        errEl.hidden = true;
      }
    }

    // Self-healing walkthrough when Google rejects this origin.
    const helpHost = document.getElementById("onboardingGoogleHelp");
    if (helpHost) {
      window.LibraryGoogleSetup?.renderInto(
        helpHost,
        authSnap?.originIssue || null,
        async () => {
          await window.LibraryGoogleAuth?.signIn?.();
          advanceToHostScan();
        },
        () => advanceToHostScan()
      );
    }

    if (authSnap?.user && authSnap?.hasToken) {
      // User is already signed in
      const card = document.createElement("div");
      card.className = "lib-google-row";
      card.style.width = "100%";
      card.style.justifyContent = "center";
      card.style.gap = "18px";
      const photo = authSnap.profile?.photoUrl || authSnap.user.photoURL;
      const name = authSnap.profile?.name || authSnap.user.displayName || "Operator";
      const email = authSnap.profile?.email || authSnap.user.email || "";

      card.innerHTML = `
        <div class="lib-google-identity">
          ${photo ? `<img class="lib-google-avatar" src="${esc(photo)}" alt="" referrerpolicy="no-referrer"/>` : ""}
          <div style="text-align:left;">
            <div class="lib-google-name">${esc(name)}</div>
            <div class="lib-google-email">${esc(email)} · Signed in with Google</div>
          </div>
        </div>
      `;

      const nextBtn = document.createElement("button");
      nextBtn.type = "button";
      nextBtn.className = "lib-setup-btn";
      nextBtn.textContent = "Scan Host Computer for Models →";
      nextBtn.onclick = () => advanceToHostScan();

      const switchBtn = document.createElement("button");
      switchBtn.type = "button";
      switchBtn.className = "lib-link-btn";
      switchBtn.textContent = "Switch Google account";
      switchBtn.onclick = async () => {
        await window.LibraryGoogleAuth?.signOut?.();
      };

      wrap.append(card, nextBtn, switchBtn);
    } else {
      // Prompt single sign-on
      const btn = window.LibraryGoogleAuth?.createSignInButton
        ? window.LibraryGoogleAuth.createSignInButton(authSnap?.isSigningIn ? "Signing in with Google…" : "Sign in with Google")
        : null;
      if (btn) {
        if (authSnap?.isSigningIn) btn.disabled = true;
        btn.onclick = async () => {
          try {
            await window.LibraryGoogleAuth?.signIn?.();
            advanceToHostScan();
          } catch (_) {}
        };
        wrap.appendChild(btn);
      }
    }
  }

  function advanceToHostScan() {
    STATE.onboardingStep = 2;
    renderOnboardingView();
    runDiscovery(true);
  }

  function renderOnboardingStep2() {
    const scanBox = document.getElementById("onboardingScanningState");
    const localFoundBox = document.getElementById("onboardingLocalFoundState");
    const noLocalBox = document.getElementById("onboardingNoLocalState");
    const listEl = document.getElementById("onboardingLocalList");
    const foundTitle = document.getElementById("onboardingLocalFoundTitle");

    if (STATE.scanning) {
      if (scanBox) scanBox.hidden = false;
      if (localFoundBox) localFoundBox.hidden = true;
      if (noLocalBox) noLocalBox.hidden = true;
      return;
    }

    if (scanBox) scanBox.hidden = true;

    // Filter discovered models for local instances (Ollama, LM Studio, reachable local)
    const localModels = STATE.discoveredModels.filter(
      (m) => m.isLocal || m.provider === "ollama" || m.provider === "lmstudio" || (m.status === "reachable" && m.provider === "local")
    );

    if (localModels.length > 0) {
      if (localFoundBox) localFoundBox.hidden = false;
      if (noLocalBox) noLocalBox.hidden = true;
      if (foundTitle) foundTitle.textContent = `Found ${localModels.length} local model${localModels.length === 1 ? "" : "s"} on host`;

      if (!STATE.selectedLocalModel || !localModels.some((m) => m.id === STATE.selectedLocalModel)) {
        STATE.selectedLocalModel = localModels[0].id;
      }

      if (listEl) {
        listEl.innerHTML = localModels
          .map((m) => {
            const isSel = m.id === STATE.selectedLocalModel;
            return `
            <label class="lib-local-model-item ${isSel ? "selected" : ""}" data-model-id="${esc(m.id)}">
              <input type="radio" name="onboardingLocalRadio" value="${esc(m.id)}" ${isSel ? "checked" : ""}/>
              <div class="lib-local-model-meta-col">
                <span class="lib-local-model-title">${esc(m.label || m.id)}</span>
                <span class="lib-local-model-sub">${esc(m.provider)} · ${esc(m.tier || "Local")} · Ready</span>
              </div>
            </label>`;
          })
          .join("");

        listEl.querySelectorAll(".lib-local-model-item").forEach((label) => {
          label.onclick = () => {
            const id = label.getAttribute("data-model-id");
            if (id) {
              STATE.selectedLocalModel = id;
              listEl.querySelectorAll(".lib-local-model-item").forEach((it) => it.classList.remove("selected"));
              label.classList.add("selected");
              const rad = label.querySelector("input[type='radio']");
              if (rad) rad.checked = true;
            }
          };
        });
      }
    } else {
      if (localFoundBox) localFoundBox.hidden = true;
      if (noLocalBox) noLocalBox.hidden = false;
    }
  }

  async function chooseGoogleForLibrarian() {
    const authState = window.LibraryGoogleAuth?.getState?.();
    const userName = authState?.profile?.name || authState?.user?.displayName || STATE.status?.userName || "Operator";
    try {
      const resp = await fetch("/api/setup/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          userName,
          userEmail: authState?.profile?.email || authState?.user?.email || STATE.status?.userEmail || "",
          googlePhotoUrl: authState?.profile?.photoUrl || authState?.user?.photoURL || STATE.status?.googlePhotoUrl || "",
          librarianModel: "gemini-4-hydrogen",
          librarianFallbackGemini: true,
          keys: collectKeys(),
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Failed to configure Librarian with Google.");
      if (data.status) applyStatusToUi(data.status);
      close();
      STATE.onCompleteCallbacks.forEach((fn) => {
        try { fn(data.status); } catch (_) {}
      });
    } catch (err) {
      alert(err.message || "Could not save configuration.");
    }
  }

  async function chooseLocalForLibrarian() {
    const selected = STATE.selectedLocalModel;
    if (!selected) {
      alert("Please select a local model from the list.");
      return;
    }
    const authState = window.LibraryGoogleAuth?.getState?.();
    const fallbackChecked = Boolean(document.getElementById("onboardingLocalFallbackCheck")?.checked);
    const userName = authState?.profile?.name || authState?.user?.displayName || STATE.status?.userName || "Operator";
    try {
      const resp = await fetch("/api/setup/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          userName,
          userEmail: authState?.profile?.email || authState?.user?.email || STATE.status?.userEmail || "",
          googlePhotoUrl: authState?.profile?.photoUrl || authState?.user?.photoURL || STATE.status?.googlePhotoUrl || "",
          librarianModel: selected,
          librarianFallbackGemini: fallbackChecked,
          keys: collectKeys(),
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Failed to set Librarian model.");
      if (data.status) applyStatusToUi(data.status);
      close();
      STATE.onCompleteCallbacks.forEach((fn) => {
        try { fn(data.status); } catch (_) {}
      });
    } catch (err) {
      alert(err.message || "Could not save local model.");
    }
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
    if (STATE.viewMode === "onboarding") {
      renderOnboardingStep1(authSnap);
      return;
    }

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
    const current = (inp.value || STATE.status?.librarianModel || DEFAULT_LIBRARIAN_MODEL).trim();
    const seen = new Set();
    const opts = [];

    const addOpt = (id, label) => {
      if (!id || seen.has(id)) return;
      seen.add(id);
      opts.push({ id, label: label || id });
    };

    addOpt("gemini-4-hydrogen", "Gemini 4 Hydrogen (Recommended Google Reasoning)");
    addOpt("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite (High Quota)");
    addOpt("gemini-helium", "Gemini Helium");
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
        : "<span>Click Scan host connections to verify endpoints and populate available models.</span>";
    }
    if (sum) sum.textContent = `${STATE.discoveredModels.length} model${STATE.discoveredModels.length === 1 ? "" : "s"}`;

    if (!list) return;
    // GGUF files found on disk — offer to serve one locally.
    const ggufList = document.getElementById("setupGgufList");
    const ggufWrap = document.getElementById("setupGgufWrap");
    const ggufMsg = document.getElementById("setupGgufMsg");
    const files = (STATE.deepScan && STATE.deepScan.gguf_files) || [];
    if (ggufWrap && ggufList) {
      if (files.length) {
        ggufWrap.hidden = false;
        ggufList.innerHTML = files
          .map((f) => `
            <div class="lib-setup-model-row">
              <div class="lib-setup-model-info">
                <span class="lib-setup-model-name">${esc(f.name)}</span>
                <span class="lib-setup-model-meta">${f.size_mb} MB · found on disk</span>
              </div>
              <button type="button" class="lib-setup-btn compact secondary" data-run-gguf="${esc(f.path)}">Run Locally</button>
            </div>`)
          .join("");
        ggufList.querySelectorAll("[data-run-gguf]").forEach((btn) => {
          btn.onclick = async () => {
            btn.disabled = true;
            btn.textContent = "Starting…";
            if (ggufMsg) { ggufMsg.hidden = false; ggufMsg.textContent = "Starting local model server…"; ggufMsg.style.color = "#bcae92"; }
            try {
              const res = await fetch("/api/setup/run-model", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ path: btn.getAttribute("data-run-gguf") }),
              });
              const out = await res.json();
              if (out?.ok) {
                if (ggufMsg) { ggufMsg.textContent = `Server running at ${out.base} — scanning…`; ggufMsg.style.color = "#b8dfb0"; }
                setTimeout(() => runDiscovery(), 4000);
              } else {
                if (ggufMsg) { ggufMsg.textContent = out?.error || "Could not start the model server."; ggufMsg.style.color = "#f1a094"; }
                btn.disabled = false;
                btn.textContent = "Run Locally";
              }
            } catch (_) {
              if (ggufMsg) { ggufMsg.textContent = "Could not start the model server."; ggufMsg.style.color = "#f1a094"; }
              btn.disabled = false;
              btn.textContent = "Run Locally";
            }
          };
        });
      } else {
        ggufWrap.hidden = true;
      }
    }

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

  async function runDiscovery(isOnboarding = false) {
    if (STATE.scanning) return;
    STATE.scanning = true;
    const scanBtn = document.getElementById("setupScanBtn");
    const errEl = document.getElementById("setupErrorMsg");
    if (scanBtn) {
      scanBtn.disabled = true;
      scanBtn.textContent = "Scanning…";
    }
    if (errEl) errEl.hidden = true;
    if (isOnboarding) renderOnboardingStep2();

    try {
      // Try the thorough deep scan first (every inference port + GGUF files);
      // fall back to the classic two-endpoint probe if it is unavailable.
      let data = null;
      try {
        const deepRes = await fetch("/api/setup/deep-scan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ deep: true }),
        });
        if (deepRes.ok) {
          const deep = await deepRes.json();
          STATE.deepScan = deep;
          data = { models: deep.models || [], endpoints: deep.endpoints || [], status: null };
        }
      } catch (_) {}
      if (!data) {
        const resp = await fetch("/api/setup/discover", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            customModelUrl: (document.getElementById("setupCustomUrl")?.value || "").trim(),
            ollamaUrl: (document.getElementById("setupOllamaUrl")?.value || "").trim(),
            keys: collectKeys(),
          }),
        });
        data = await resp.json();
        if (!resp.ok) throw new Error(data.error || "Discovery failed");
      }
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
        scanBtn.textContent = "Scan host connections";
      }
      if (isOnboarding || STATE.viewMode === "onboarding") {
        renderOnboardingStep2();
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

  async function open(opts = {}) {
    ensureDom();
    const wrap = document.getElementById("libSetupBackdrop");
    wrap.classList.add("on");

    const mode = opts.mode || (STATE.status && !STATE.status.setupCompleted ? "onboarding" : "full");
    setViewMode(mode);

    if (window.LibraryGoogleAuth?.init) {
      window.LibraryGoogleAuth.init()
        .then((snap) => renderGoogleAuthSection(snap))
        .catch(() => {});
    }
    try {
      const res = await fetch("/api/setup/status");
      if (res.ok) {
        const st = await res.json();
        applyStatusToUi(st);
        if (!opts.mode && !st.setupCompleted) {
          setViewMode("onboarding");
        }
      }
    } catch (_) {}
  }

  function openOnboarding() {
    STATE.onboardingStep = 1;
    open({ mode: "onboarding" });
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

  window.LibrarySetup = { init, open, openOnboarding, close };
})();
