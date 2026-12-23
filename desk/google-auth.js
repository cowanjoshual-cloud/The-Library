/* Client-side Firebase Auth + Google OAuth manager (in-memory token cache only; never persists tokens to storage). */
(function () {
  const DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/gmail.modify",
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
  const listeners = new Set();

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

  async function init() {
    if (authInitialized) return snapshot();
    if (initPromise) return initPromise;

    initPromise = (async () => {
      try {
        const res = await fetch("/api/google/config");
        const cfg = res.ok ? await res.json() : null;
        if (cfg && Array.isArray(cfg.scopes) && cfg.scopes.length) {
          configuredScopes = cfg.scopes;
        }
        if (cfg && cfg.firebaseConfig && window.firebase) {
          const app = window.firebase.apps?.length
            ? window.firebase.app()
            : window.firebase.initializeApp(cfg.firebaseConfig);
          firebaseAuth = window.firebase.auth(app);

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
        } else {
          isCheckingAuth = false;
          notify();
        }
      } catch (err) {
        lastError = err?.message || "Failed to initialize Google sign-in";
        isCheckingAuth = false;
        notify();
      } finally {
        authInitialized = true;
      }
      return snapshot();
    })();

    return initPromise;
  }

  async function signIn() {
    await init();
    if (!firebaseAuth || !window.firebase?.auth?.GoogleAuthProvider) {
      lastError = "Google sign-in is not configured in this environment.";
      notify();
      throw new Error(lastError);
    }
    if (isSigningIn) return snapshot();

    isSigningIn = true;
    lastError = "";
    notify();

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
    } catch (err) {
      cachedAccessToken = null;
      lastError = err?.message || "Google sign-in cancelled or failed.";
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
