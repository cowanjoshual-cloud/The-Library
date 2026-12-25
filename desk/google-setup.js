/* The Library — Self-Healing Google Authorization Walkthrough.

   Shown when Google rejects sign-in because this browser origin is not in
   the Firebase project's authorized domains (or the OAuth client's
   JavaScript origins). Instead of dead-ending with an error it opens the
   right Google console pages for the user, tells them exactly what to paste
   where, and offers one-click retry — plus a skip that keeps them moving. */
(function () {
  let helpData = null;

  function esc(s) {
    return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  async function loadHelp() {
    if (helpData) return helpData;
    try {
      const res = await fetch("/api/google/authorize-help");
      if (res.ok) helpData = await res.json();
    } catch (_) {}
    return helpData;
  }

  function copyToClipboard(text) {
    try {
      if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
    } catch (_) {}
    return Promise.resolve();
  }

  function buildCard(originIssue, onRetry) {
    const card = document.createElement("div");
    card.className = "portal-help-card";
    card.style.cssText =
      "margin-top:10px;width:100%;text-align:left;background:rgba(13,10,20,0.75);border:1px solid rgba(201,162,77,0.35);border-radius:8px;padding:14px 16px;display:flex;flex-direction:column;gap:10px;font-size:13px;color:#e8dcc0;";

    const origin = esc(originIssue?.origin || window.location.origin);
    const hostname = esc(originIssue?.hostname || window.location.hostname);

    card.innerHTML = `
      <div style="font-family:Cinzel,Georgia,serif;font-size:14px;color:#c9a24d;">Google sign-in needs a one-time setup for this address</div>
      <p style="margin:0;line-height:1.5;">
        Google only allows sign-in from addresses listed in this Library's
        Google Cloud project. <strong>${origin}</strong> is not on that list yet,
        so the sign-in popup was rejected. This takes about a minute and only
        happens once per address.
      </p>
      <div style="display:flex;flex-direction:column;gap:8px;counter-reset:step;">
        <div style="display:flex;gap:8px;align-items:baseline;">
          <span style="color:#c9a24d;font-weight:bold;">1.</span>
          <span>Open the Firebase console <button type="button" id="helpOpenFb" class="portal-link" style="background:none;border:none;padding:0;font-size:13px;color:#e6c476;text-decoration:underline;cursor:pointer;">here</button>
          and sign in with the account that runs this Library.</span>
        </div>
        <div style="display:flex;gap:8px;align-items:baseline;">
          <span style="color:#c9a24d;font-weight:bold;">2.</span>
          <span>Go to <strong>Authentication → Settings → Authorized domains</strong>,
          click <strong>Add domain</strong>, and paste:</span>
        </div>
        <div style="display:flex;gap:6px;align-items:center;padding-left:22px;">
          <code style="flex:1;background:#0d0a14;border:1px solid rgba(201,162,77,0.3);border-radius:4px;padding:6px 10px;font-size:12px;color:#f2ead2;overflow-x:auto;white-space:nowrap;">${origin}</code>
          <button type="button" id="helpCopyOrigin" class="portal-btn secondary" style="min-height:30px;padding:4px 10px;font-size:11px;">Copy</button>
        </div>
        <div style="display:flex;gap:8px;align-items:baseline;">
          <span style="color:#c9a24d;font-weight:bold;">3.</span>
          <span>Then open the OAuth client page
          <button type="button" id="helpOpenGcp" class="portal-link" style="background:none;border:none;padding:0;font-size:13px;color:#e6c476;text-decoration:underline;cursor:pointer;">here</button>,
          find <strong>Authorized JavaScript origins</strong>, and add the same address if it is missing.</span>
        </div>
        <div style="display:flex;gap:8px;align-items:baseline;">
          <span style="color:#c9a24d;font-weight:bold;">4.</span>
          <span>Come back and press <strong>Retry sign-in</strong> below.</span>
        </div>
      </div>
      <div id="helpStatus" style="font-size:12px;color:#bcae92;" hidden></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button type="button" id="helpRetry" class="portal-btn" style="min-height:34px;padding:6px 14px;font-size:12px;">Retry sign-in</button>
        <button type="button" id="helpSkip" class="portal-btn secondary" style="min-height:34px;padding:6px 14px;font-size:12px;">Continue without Google</button>
      </div>
    `;

    const statusEl = card.querySelector("#helpStatus");
    card.querySelector("#helpOpenFb").onclick = async () => {
      const data = await loadHelp();
      if (data?.firebaseConsoleUrl) window.open(data.firebaseConsoleUrl, "_blank", "noopener");
      statusEl.hidden = false;
      statusEl.textContent = "Console opened in a new tab. Add the domain, then press Retry.";
    };
    card.querySelector("#helpOpenGcp").onclick = async () => {
      const data = await loadHelp();
      if (data?.gcpOAuthClientUrl) window.open(data.gcpOAuthClientUrl, "_blank", "noopener");
      statusEl.hidden = false;
      statusEl.textContent = "OAuth client page opened in a new tab.";
    };
    card.querySelector("#helpCopyOrigin").onclick = () => {
      copyToClipboard(originIssue?.origin || window.location.origin).then(() => {
        statusEl.hidden = false;
        statusEl.textContent = "Address copied to clipboard.";
      });
    };
    const retryBtn = card.querySelector("#helpRetry");
    retryBtn.onclick = async () => {
      retryBtn.disabled = true;
      retryBtn.textContent = "Signing in…";
      try {
        await onRetry();
      } catch (_) {
        retryBtn.disabled = false;
        retryBtn.textContent = "Retry sign-in";
      }
    };
    card.querySelector("#helpSkip").onclick = () => {
      card.dispatchEvent(new CustomEvent("library-help-skip", { bubbles: true }));
    };
    return card;
  }

  /** Render (or hide) the walkthrough inside container. */
  function renderInto(container, originIssue, onRetry, onSkip) {
    if (!container) return;
    container.replaceChildren();
    if (!originIssue) {
      container.hidden = true;
      return;
    }
    container.hidden = false;
    const card = buildCard(originIssue, onRetry);
    if (typeof onSkip === "function") {
      card.addEventListener("library-help-skip", onSkip, { once: true });
    }
    container.appendChild(card);
    loadHelp();
  }

  window.LibraryGoogleSetup = { renderInto };
})();
