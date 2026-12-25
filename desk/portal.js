/* The Library — Full-Screen Initial Google OAuth & Host Onboarding Portal */
(function () {
  const PORTAL_STORAGE_KEY = "library_setup_completed";

  const STATE = {
    step: 1, // 1: Google SSO, 2: Host Model Scanner
    discoveredModels: [],
    endpoints: [],
    selectedLocalModel: "",
    scanning: false,
    entering: false,
    eventsBound: false,
  };

  function esc(s) {
    return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  function getPortalEl() {
    return document.getElementById("libInitialPortal");
  }

  function bindPortalEvents() {
    const portal = getPortalEl();
    if (!portal || STATE.eventsBound) return;
    STATE.eventsBound = true;

    const guestBtn = portal.querySelector("#portalGuestBtn");
    if (guestBtn) guestBtn.onclick = () => advanceToStep2();

    const initialGsiBtn = portal.querySelector("#portalInitialGsiBtn");
    if (initialGsiBtn) {
      initialGsiBtn.onclick = () => triggerSignIn();
    }

    const enterGoogleBtn = portal.querySelector("#portalEnterWithGoogleBtn");
    if (enterGoogleBtn) {
      enterGoogleBtn.onclick = () => enterLibrary({ librarianModel: "gemini-4-hydrogen", librarianFallbackGemini: true });
    }

    const preferGoogleBtn = portal.querySelector("#portalUseGoogleInsteadBtn");
    if (preferGoogleBtn) {
      preferGoogleBtn.onclick = () => enterLibrary({ librarianModel: "gemini-4-hydrogen", librarianFallbackGemini: true });
    }

    const enterLocalBtn = portal.querySelector("#portalEnterWithLocalBtn");
    if (enterLocalBtn) {
      enterLocalBtn.onclick = () => {
        const selected = STATE.selectedLocalModel || "gemini-4-hydrogen";
        const fallback = Boolean(portal.querySelector("#portalFallbackCheck")?.checked);
        enterLibrary({ librarianModel: selected, librarianFallbackGemini: fallback });
      };
    }

    const manualBtn = portal.querySelector("#portalManualConfigBtn");
    if (manualBtn) {
      manualBtn.onclick = () => {
        close();
        window.LibrarySetup?.open?.({ mode: "full" });
      };
    }

    const saveTokenBtn = portal.querySelector("#portalSaveTokenBtn");
    if (saveTokenBtn) {
      saveTokenBtn.onclick = async () => {
        const inp = portal.querySelector("#portalTokenInput");
        const token = inp ? inp.value.trim() : "";
        const errBox = document.getElementById("portalAuthError");
        if (!token) {
          if (errBox) {
            errBox.textContent = "Please enter a valid OAuth access token.";
            errBox.hidden = false;
          }
          return;
        }
        try {
          saveTokenBtn.disabled = true;
          saveTokenBtn.textContent = "Connecting…";
          const res = await fetch("/api/google/profile", {
            headers: { Authorization: "Bearer " + token },
          });
          if (!res.ok) throw new Error("Invalid or expired OAuth access token.");
          await res.json();
          advanceToStep2();
        } catch (err) {
          if (errBox) {
            errBox.textContent = err?.message || "Token verification failed.";
            errBox.hidden = false;
          }
        } finally {
          saveTokenBtn.disabled = false;
          saveTokenBtn.textContent = "Connect";
        }
      };
    }
  }

  async function triggerSignIn() {
    const errBox = document.getElementById("portalAuthError");
    if (errBox) errBox.hidden = true;
    try {
      if (window.LibraryGoogleAuth?.signIn) {
        await window.LibraryGoogleAuth.signIn();
        advanceToStep2();
      }
    } catch (err) {
      if (errBox) {
        errBox.textContent = err?.message || "Sign-in failed. Please try again.";
        errBox.hidden = false;
      }
    }
  }

  function renderStep1() {
    bindPortalEvents();
    const step1View = document.getElementById("portalStep1View");
    const step2View = document.getElementById("portalStep2View");
    const gsiWrap = document.getElementById("portalGsiWrap");
    const errBox = document.getElementById("portalAuthError");
    if (!step1View || !step2View) return;

    step1View.hidden = false;
    step2View.hidden = true;

    const authSnap = window.LibraryGoogleAuth?.getState?.() || null;
    if (errBox) {
      if (authSnap?.lastError) {
        errBox.textContent = authSnap.lastError;
        errBox.hidden = false;
      } else {
        errBox.hidden = true;
      }
    }

    // Self-healing walkthrough when Google rejects this origin.
    const helpHost = document.getElementById("portalGoogleHelp");
    if (helpHost) {
      window.LibraryGoogleSetup?.renderInto(
        helpHost,
        authSnap?.originIssue || null,
        () => triggerSignIn(),
        () => advanceToStep2()
      );
    }

    if (gsiWrap) {
      if (authSnap?.user && authSnap?.hasToken) {
        // User already authenticated
        gsiWrap.replaceChildren();
        const userCard = document.createElement("div");
        userCard.className = "portal-user-card";
        userCard.style.width = "100%";
        const photo = authSnap.profile?.photoUrl || authSnap.user.photoURL;
        const name = authSnap.profile?.name || authSnap.user.displayName || "Operator";
        const email = authSnap.profile?.email || authSnap.user.email || "";
        userCard.innerHTML = `
          <div class="portal-user-meta">
            ${photo ? `<img class="portal-user-avatar" src="${esc(photo)}" alt="" referrerpolicy="no-referrer"/>` : ""}
            <div>
              <div class="portal-user-name">${esc(name)}</div>
              <div class="portal-user-email">${esc(email)} · Signed In</div>
            </div>
          </div>
          <button type="button" class="portal-btn" id="portalContinueAuthBtn">Continue to Host Scan →</button>
        `;
        const contBtn = userCard.querySelector("#portalContinueAuthBtn");
        if (contBtn) contBtn.onclick = () => advanceToStep2();
        gsiWrap.appendChild(userCard);
      } else if (window.LibraryGoogleAuth?.createSignInButton) {
        // Render updated SDK button
        gsiWrap.replaceChildren();
        const btn = window.LibraryGoogleAuth.createSignInButton(authSnap?.isSigningIn ? "Signing in with Google…" : "Sign in with Google");
        if (authSnap?.isSigningIn) btn.disabled = true;
        btn.onclick = () => triggerSignIn();
        gsiWrap.appendChild(btn);
      }
    }
  }

  function advanceToStep2() {
    STATE.step = 2;
    bindPortalEvents();
    const step1View = document.getElementById("portalStep1View");
    const step2View = document.getElementById("portalStep2View");
    if (step1View) step1View.hidden = true;
    if (step2View) step2View.hidden = false;

    // Populate user profile info
    const authSnap = window.LibraryGoogleAuth?.getState?.();
    const nameEl = document.getElementById("portalUserName");
    const emailEl = document.getElementById("portalUserEmail");
    const avatarEl = document.getElementById("portalUserAvatar");

    const name = authSnap?.profile?.name || authSnap?.user?.displayName || "Operator";
    const email = authSnap?.profile?.email || authSnap?.user?.email || "Local Guest";
    const photo = authSnap?.profile?.photoUrl || authSnap?.user?.photoURL || "";

    if (nameEl) nameEl.textContent = name;
    if (emailEl) emailEl.textContent = email + (authSnap?.hasToken ? " · Google & Gmail Active" : "");
    if (avatarEl) {
      if (photo) {
        avatarEl.src = photo;
        avatarEl.hidden = false;
      } else {
        avatarEl.hidden = true;
      }
    }

    runHostScan();
  }

  async function runHostScan() {
    STATE.scanning = true;
    const scanBox = document.getElementById("portalScanningBox");
    const localFoundBox = document.getElementById("portalLocalFoundBox");
    const noLocalBox = document.getElementById("portalNoLocalBox");
    const listEl = document.getElementById("portalLocalList");
    const countEl = document.getElementById("portalLocalFoundCount");

    if (scanBox) scanBox.hidden = false;
    if (localFoundBox) localFoundBox.hidden = true;
    if (noLocalBox) noLocalBox.hidden = true;

    try {
      const resp = await fetch("/api/setup/discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await resp.json();
      STATE.discoveredModels = data.models || [];
      STATE.endpoints = data.endpoints || [];
    } catch (_) {
      STATE.discoveredModels = [];
    } finally {
      STATE.scanning = false;
      if (scanBox) scanBox.hidden = true;

      // Filter for local models
      const localModels = STATE.discoveredModels.filter(
        (m) => m.isLocal || m.provider === "ollama" || m.provider === "lmstudio" || (m.status === "reachable" && m.provider === "local")
      );

      if (localModels.length > 0) {
        if (localFoundBox) localFoundBox.hidden = false;
        if (noLocalBox) noLocalBox.hidden = true;
        if (countEl) countEl.textContent = `Found ${localModels.length} Local Model${localModels.length === 1 ? "" : "s"} Running on Host`;

        if (!STATE.selectedLocalModel || !localModels.some((m) => m.id === STATE.selectedLocalModel)) {
          STATE.selectedLocalModel = localModels[0].id;
        }

        if (listEl) {
          listEl.innerHTML = localModels
            .map((m) => {
              const isSel = m.id === STATE.selectedLocalModel;
              return `
              <label class="portal-local-row ${isSel ? "selected" : ""}" data-model-id="${esc(m.id)}">
                <input type="radio" name="portalLocalModelRadio" value="${esc(m.id)}" ${isSel ? "checked" : ""}/>
                <div style="display:flex;flex-direction:column;min-width:0;gap:2px;">
                  <span style="font-family:ui-monospace,Menlo,monospace;font-size:13px;color:#f7ecd2;">${esc(m.label || m.id)}</span>
                  <span style="font-size:12px;color:#bcae92;">${esc(m.provider)} · ${esc(m.tier || "Local")} · Ready</span>
                </div>
              </label>`;
            })
            .join("");

          listEl.querySelectorAll(".portal-local-row").forEach((row) => {
            row.onclick = () => {
              const id = row.getAttribute("data-model-id");
              if (id) {
                STATE.selectedLocalModel = id;
                listEl.querySelectorAll(".portal-local-row").forEach((r) => r.classList.remove("selected"));
                row.classList.add("selected");
                const rad = row.querySelector("input[type='radio']");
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
  }

  async function enterLibrary(config = {}) {
    if (STATE.entering) return;
    STATE.entering = true;

    const authSnap = window.LibraryGoogleAuth?.getState?.();
    const userName = authSnap?.profile?.name || authSnap?.user?.displayName || "Operator";
    const userEmail = authSnap?.profile?.email || authSnap?.user?.email || "";
    const googlePhotoUrl = authSnap?.profile?.photoUrl || authSnap?.user?.photoURL || "";
    const librarianModel = config.librarianModel || "gemini-4-hydrogen";
    const librarianFallbackGemini = typeof config.librarianFallbackGemini === "boolean" ? config.librarianFallbackGemini : true;

    try {
      await fetch("/api/setup/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          userName,
          userEmail,
          googlePhotoUrl,
          librarianModel,
          librarianFallbackGemini,
        }),
      });
    } catch (_) {}

    try {
      localStorage.setItem(PORTAL_STORAGE_KEY, "1");
    } catch (_) {}

    // Dissolve portal and reveal Reading Room
    const portal = getPortalEl();
    if (portal) {
      portal.classList.add("dissolving");
      setTimeout(() => {
        document.documentElement.classList.remove("portal-pending");
        portal.hidden = true;
        portal.classList.remove("dissolving");
        portal.style.display = "none";
      }, 480);
    } else {
      document.documentElement.classList.remove("portal-pending");
    }

    if (typeof window.refreshRoom === "function") {
      window.refreshRoom();
    }
    const brandBtn = document.getElementById("brandSetupBtn");
    const badge = document.getElementById("wordmarkUserBadge");
    const first = userName && userName !== "Operator" ? userName.split(/\s+/)[0] : "";
    if (badge && first) {
      badge.textContent = first;
      badge.hidden = false;
    }
    if (brandBtn) {
      brandBtn.title = `The Library · Operator: ${userName} · Click to reassign models & setup`;
    }

    STATE.entering = false;
  }

  function open() {
    STATE.step = 1;
    bindPortalEvents();
    const portal = getPortalEl();
    if (portal) {
      portal.hidden = false;
      portal.style.display = "flex";
      portal.classList.remove("dissolving");
      document.documentElement.classList.add("portal-pending");
    }
    renderStep1();
  }

  function close() {
    const portal = getPortalEl();
    if (portal) {
      portal.classList.add("dissolving");
      setTimeout(() => {
        document.documentElement.classList.remove("portal-pending");
        portal.hidden = true;
        portal.style.display = "none";
        portal.classList.remove("dissolving");
      }, 350);
    } else {
      document.documentElement.classList.remove("portal-pending");
    }
  }

  async function checkInitialLaunch() {
    bindPortalEvents();
    let completedLocally = false;
    try {
      completedLocally = localStorage.getItem(PORTAL_STORAGE_KEY) === "1";
    } catch (_) {}

    if (completedLocally) {
      close();
      return;
    }

    try {
      const res = await fetch("/api/setup/status");
      if (res.ok) {
        const st = await res.json();
        const authSnap = window.LibraryGoogleAuth?.getState?.();
        if (st.setupCompleted && (st.userName || authSnap?.user)) {
          try {
            localStorage.setItem(PORTAL_STORAGE_KEY, "1");
          } catch (_) {}
          close();
          return;
        }
      }
    } catch (_) {}

    // First run active: render Step 1
    open();
  }

  function init() {
    bindPortalEvents();
    if (window.LibraryGoogleAuth?.onChange) {
      window.LibraryGoogleAuth.onChange(() => {
        if (STATE.step === 1) {
          renderStep1();
        }
      });
    }
    checkInitialLaunch();
  }

  window.LibraryPortal = {
    init,
    open,
    close,
    advanceToStep2,
    enterLibrary,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
