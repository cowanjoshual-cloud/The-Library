/* Client-side Firebase Auth + Google OAuth manager (in-memory token cache only; never persists tokens to storage). */
(function () {
  const DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/contacts.readonly",
  ];

  // Access token held strictly in memory for the current tab session.
  let cachedAccessToken = null;
  let firebaseAuth = null;
  let configuredScopes = [...DEFAULT_SCOPES];
  let currentUser = null;
  let currentProfile = null;
  let isCheckingAuth = true;
  let isSigningIn = false;
  let authInitialized = false;
  let initPromise = null;
  let lastError = "";
  // Set when Google rejects sign-in because the current browser origin is not
  // in the Firebase project's authorized domains / OAuth client's JavaScript
  // origins. Drives the self-healing setup walkthrough.
  let originIssue = null;
  const listeners = new Set();

  function classifyOriginIssue(err) {
    const msg = String(err?.message || err?.code || "").toLowerCase();
    if (
      msg.includes("origin_mismatch") ||
      msg.includes("unauthorized-domain") ||
      msg.includes("invalid_origin") ||
      msg.includes("redirect_uri_mismatch")
    ) {
      originIssue = {
        origin: window.location.origin,
        hostname: window.location.hostname || "this host",
      };
      return true;
    }
    return false;
  }

  function snapshot() {
    const needsAuth = !currentUser || !cachedAccessToken;
    return {
      configured: Boolean(firebaseAuth),
      isCheckingAuth,
      isSigningIn,
      needsAuth,
      hasToken: Boolean(cachedAccessToken),
      user: currentUser
        ? {
            uid: currentUser.uid,
            displayName: currentUser.displayName || "",
            email: currentUser.email || "",
            photoURL: currentUser.photoURL || "",
          }
        : null,
      profile: currentProfile,
      lastError,
      scopes: [...configuredScopes],
      originIssue,
    };
  }

  function notify() {
    const snap = snapshot();
    for (const fn of listeners) {
      try {
        fn(snap);
      } catch (_) {}
    }
  }

  async function syncProfileFromServer(token) {
    if (!token) return null;
    try {
      const res = await fetch("/api/google/profile", {
        headers: { Authorization: "Bearer " + token },
      });
      if (res.status === 401) {
        cachedAccessToken = null;
        notify();
        return null;
      }
      if (!res.ok) return null;
      const profile = await res.json();
      currentProfile = profile;
      notify();
      return profile;
    } catch (_) {
      return null;
    }
  }

  function loadExternalScript(src) {
    return new Promise((resolve, reject) => {
      const existing = Array.from(document.querySelectorAll("script")).find((s) => s.src === src);
      if (existing) {
        if (existing.dataset.loaded === "1") return resolve();
        existing.addEventListener("load", () => resolve(), { once: true });
        existing.addEventListener("error", () => reject(new Error("Failed to load " + src)), { once: true });
        return;
      }
      const script = document.createElement("script");
      script.src = src;
      script.async = true;
      script.onload = () => {
        script.dataset.loaded = "1";
        resolve();
      };
      script.onerror = () => reject(new Error("Failed to load " + src));
      document.head.appendChild(script);
    });
  }

  async function ensureFirebaseSdk() {
    if (window.firebase?.auth?.GoogleAuthProvider) return true;
    const cdnBase = "https://www.gstatic.com/firebasejs/10.14.1";
    try {
      if (!window.firebase?.initializeApp) {
        await loadExternalScript(cdnBase + "/firebase-app-compat.js");
      }
      if (!window.firebase?.auth?.GoogleAuthProvider) {
        await loadExternalScript(cdnBase + "/firebase-auth-compat.js");
      }
    } catch (_) {
      return Boolean(window.firebase?.auth?.GoogleAuthProvider);
    }
    return Boolean(window.firebase?.auth?.GoogleAuthProvider);
  }

  function formatSignInError(err) {
    const msg = String(err?.message || err?.code || "").toLowerCase();
    const host = window.location.hostname || "this host";
    if (msg.includes("origin_mismatch") || msg.includes("unauthorized-domain")) {
      return `Google OAuth origin mismatch for "${host}". Click "Continue as Local Operator" below to enter immediately with your server AI Studio key!`;
    }
    if (msg.includes("popup-blocked")) {
      return "Google sign-in popup was blocked by your browser. Allow popups for this site and try again.";
    }
    if (msg.includes("popup-closed-by-user") || msg.includes("cancelled-popup-request")) {
      return "Google sign-in popup was closed before finishing. Click Sign in with Google to try again.";
    }
    if (msg.includes("operation-not-allowed")) {
      return "Google provider is not enabled in Firebase Authentication for this project.";
    }
    if (msg.includes("network-request-failed")) {
      return "Network error while contacting Google / Firebase Auth.";
    }
    return err?.message || "Google sign-in cancelled or failed.";
  }

  async function init() {
    if (authInitialized && firebaseAuth && window.firebase?.auth?.GoogleAuthProvider) {
      return snapshot();
    }
    if (initPromise) return initPromise;

    initPromise = (async () => {
      try {
        const res = await fetch("/api/google/config");
        if (!res.ok) {
          lastError = `Google config endpoint unavailable (HTTP ${res.status}).`;
          isCheckingAuth = false;
          notify();
          return snapshot();
        }
        const cfg = await res.json();
        if (cfg && Array.isArray(cfg.scopes) && cfg.scopes.length) {
          configuredScopes = cfg.scopes;
        }
        if (!cfg || !cfg.firebaseConfig) {
          lastError = "Google Sign-In config missing (/api/google/config). Ensure firebase-applet-config.json is present.";
          isCheckingAuth = false;
          notify();
          return snapshot();
        }

        const sdkReady = await ensureFirebaseSdk();
        if (!sdkReady) {
          lastError = "Firebase Auth SDK failed to load. Check internet access or run npm install.";
          isCheckingAuth = false;
          notify();
          return snapshot();
        }

        const app = window.firebase.apps?.length
          ? window.firebase.app()
          : window.firebase.initializeApp(cfg.firebaseConfig);
        firebaseAuth = window.firebase.auth(app);
        lastError = "";

        if (!authInitialized) {
          firebaseAuth.onAuthStateChanged((user) => {
            currentUser = user || null;
            isCheckingAuth = false;
            if (user) {
              if (!cachedAccessToken && !isSigningIn) {
                cachedAccessToken = null;
              }
            } else {
              cachedAccessToken = null;
              currentProfile = null;
            }
            notify();
          });
        }
        authInitialized = true;
      } catch (err) {
        lastError = err?.message || "Failed to initialize Google sign-in";
        isCheckingAuth = false;
        notify();
      } finally {
        initPromise = null;
      }
      return snapshot();
    })();

    return initPromise;
  }

  async function signInWithGisFallback(scopes) {
    await loadExternalScript("https://accounts.google.com/gsi/client");
    return new Promise((resolve, reject) => {
      if (!window.google?.accounts?.oauth2) {
        return reject(new Error("Google Identity Services library failed to load."));
      }
      const clientId = "633555865396-do441aemtt20h5jl4gfd09kctonsldl6.apps.googleusercontent.com";
      const client = window.google.accounts.oauth2.initTokenClient({
        client_id: clientId,
        scope: scopes.join(" "),
        callback: async (response) => {
          if (response && response.access_token) {
            cachedAccessToken = response.access_token;
            currentUser = {
              uid: "google-operator",
              displayName: "Operator",
              email: "",
              photoURL: "",
            };
            const profile = await syncProfileFromServer(cachedAccessToken);
            if (profile) {
              currentUser.displayName = profile.name || "Operator";
              currentUser.email = profile.email || "";
              currentUser.photoURL = profile.photoUrl || "";
            }
            notify();
            resolve(snapshot());
          } else {
            reject(new Error("Google OAuth token request failed or cancelled."));
          }
        },
        error_callback: (err) => {
          reject(new Error(err?.message || "Google OAuth popup cancelled or failed."));
        },
      });
      client.requestAccessToken({ prompt: "select_account" });
    });
  }

  async function signIn() {
    await init();
    if (isSigningIn) return snapshot();

    isSigningIn = true;
    lastError = "";
    originIssue = null;
    notify();

    try {
      if (firebaseAuth && window.firebase?.auth?.GoogleAuthProvider) {
        try {
          const provider = new window.firebase.auth.GoogleAuthProvider();
          for (const scope of configuredScopes) {
            provider.addScope(scope);
          }
          provider.setCustomParameters({ prompt: "select_account" });

          const result = await firebaseAuth.signInWithPopup(provider);
          const cred = window.firebase.auth.GoogleAuthProvider.credentialFromResult(result);
          cachedAccessToken = cred?.accessToken || null;
          currentUser = result?.user || firebaseAuth.currentUser || null;

          if (!cachedAccessToken) {
            throw new Error("Google sign-in succeeded without an OAuth access token. Try again and grant Gmail & profile permissions.");
          }

          await syncProfileFromServer(cachedAccessToken);
          notify();
          return snapshot();
        } catch (fbErr) {
          const code = String(fbErr?.code || "").toLowerCase();
          if (code === "auth/unauthorized-domain" || code === "auth/operation-not-allowed" || code === "auth/network-request-failed") {
            // Automatically fall back to Google Identity Services token client
            return await signInWithGisFallback(configuredScopes);
          }
          throw fbErr;
        }
      } else {
        return await signInWithGisFallback(configuredScopes);
      }
    } catch (err) {
      cachedAccessToken = null;
      classifyOriginIssue(err);
      lastError = formatSignInError(err);
      notify();
      throw err;
    } finally {
      isSigningIn = false;
      notify();
    }
  }

  async function signOut(opts = {}) {
    cachedAccessToken = null;
    currentProfile = null;
    lastError = "";
    if (firebaseAuth) {
      try {
        await firebaseAuth.signOut();
      } catch (_) {}
    }
    currentUser = null;
    try {
      await fetch("/api/google/signout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clearUserName: Boolean(opts.clearUserName) }),
      });
    } catch (_) {}
    notify();
    return snapshot();
  }

  async function refreshProfile() {
    if (!cachedAccessToken) return null;
    return await syncProfileFromServer(cachedAccessToken);
  }

  function handleUnauthorized() {
    cachedAccessToken = null;
    lastError = "Your Google session expired. Sign in again to continue Gmail access.";
    notify();
  }

  function getAccessToken() {
    return cachedAccessToken;
  }

  function authHeaders() {
    return cachedAccessToken ? { Authorization: "Bearer " + cachedAccessToken } : {};
  }

  function onChange(fn) {
    if (typeof fn !== "function") return () => {};
    listeners.add(fn);
    try {
      fn(snapshot());
    } catch (_) {}
    return () => listeners.delete(fn);
  }

  function createSignInButton(labelText) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "gsi-material-button";
    btn.setAttribute("aria-label", labelText || "Sign in with Google");
    btn.innerHTML =
      '<div class="gsi-material-button-state"></div>' +
      '<div class="gsi-material-button-content-wrapper">' +
      '<div class="gsi-material-button-icon">' +
      '<svg version="1.1" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" style="display:block;">' +
      '<path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"></path>' +
      '<path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"></path>' +
      '<path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"></path>' +
      '<path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"></path>' +
      '<path fill="none" d="M0 0h48v48H0z"></path>' +
      "</svg>" +
      "</div>" +
      '<span class="gsi-material-button-contents"></span>' +
      "</div>";
    btn.querySelector(".gsi-material-button-contents").textContent = labelText || "Sign in with Google";
    btn.onclick = () => {
      signIn().catch(() => {});
    };
    return btn;
  }

  window.LibraryGoogleAuth = {
    init,
    signIn,
    signOut,
    refreshProfile,
    getState: snapshot,
    getAccessToken,
    authHeaders,
    handleUnauthorized,
    onChange,
    createSignInButton,
  };
})();
