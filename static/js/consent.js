(() => {
  const banner = document.querySelector("[data-cookie-banner]");
  if (!banner) return;
  const settings = document.querySelectorAll("[data-cookie-settings]");
  const cookieName = "ewm_analytics_consent";
  const visitorKey = "ewm_monthly_visitor";
  const sessionKey = "ewm_live_tab";
  const readChoice = () => document.cookie.split(";").map(value => value.trim()).find(value =>
    value === cookieName + "=yes" || value === cookieName + "=no")?.split("=")[1];
  const privacySignal = navigator.doNotTrack === "1" || navigator.globalPrivacyControl === true;
  const allowed = () => !privacySignal && readChoice() === "yes";
  const grant = document.querySelector('meta[name="ewm-browser-view"]');
  const measurementId = banner.dataset.measurementId.trim();
  const hasGoogleAnalytics = /^G-[A-Z0-9]+$/i.test(measurementId);
  const secure = location.protocol === "https:" ? "; Secure" : "";
  let pendingView = grant?.content;
  let googleLoaded = false;
  let pulseTimer;
  let openedBy;
  let channel;
  try {
    channel = new BroadcastChannel("ewm-cookie-consent");
  } catch { /* A new page or tab visibility change also rechecks the cookie. */ }

  function startGoogleAnalytics() {
    if (!hasGoogleAnalytics) return;
    window["ga-disable-" + measurementId] = false;
    if (googleLoaded) {
      window.gtag("consent", "update", {analytics_storage: "granted"});
      return;
    }
    window.dataLayer = window.dataLayer || [];
    window.gtag = function () { window.dataLayer.push(arguments); };
    window.gtag("consent", "default", {
      analytics_storage: "granted", ad_storage: "denied",
      ad_user_data: "denied", ad_personalization: "denied",
    });
    window.gtag("js", new Date());
    window.gtag("config", measurementId, {
      allow_google_signals: false, allow_ad_personalization_signals: false,
    });
    const tag = document.createElement("script");
    tag.async = true;
    tag.src = "https://www.googletagmanager.com/gtag/js?id=" + encodeURIComponent(measurementId);
    document.head.append(tag);
    googleLoaded = true;
  }

  function clearAnalytics() {
    if (hasGoogleAnalytics) window["ga-disable-" + measurementId] = true;
    if (googleLoaded) window.gtag("consent", "update", {analytics_storage: "denied"});
    try {
      localStorage.removeItem(visitorKey);
      sessionStorage.removeItem(sessionKey);
    } catch { /* Storage is unavailable in this browser. */ }
    for (const value of document.cookie.split(";")) {
      const name = value.split("=")[0].trim();
      if (!/^_(?:ga(?:_[A-Z0-9]+)?|gid|gat(?:_[A-Z0-9_]+)?)$/i.test(name)) continue;
      const expire = name + "=; Max-Age=0; Path=/" + secure;
      document.cookie = expire;
      document.cookie = expire + "; Domain=" + location.hostname;
    }
  }

  const browserId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), byte =>
    byte.toString(16).padStart(2, "0")).join("");

  function monthlyVisitor(month) {
    const [storedMonth, id] = (localStorage.getItem(visitorKey) || "").split(":");
    if (storedMonth === month && /^[0-9a-f]{32}$/.test(id)) return id;
    if (storedMonth > month) return undefined;
    const next = browserId();
    localStorage.setItem(visitorKey, month + ":" + next);
    return next;
  }

  function pulse() {
    if (!allowed() || document.hidden || document.prerendering || !grant || !navigator.sendBeacon) return;
    try {
      let session = sessionStorage.getItem(sessionKey);
      if (!/^[0-9a-f]{32}$/.test(session || "")) {
        session = browserId();
        sessionStorage.setItem(sessionKey, session);
      }
      const payload = {session, path: location.pathname,
        referrer: document.referrer ? new URL(document.referrer).origin : ""};
      if (pendingView) {
        payload.view = pendingView;
        payload.visitor = monthlyVisitor(grant.dataset.month);
      }
      const body = new Blob([JSON.stringify(payload)], {type: "application/json"});
      if (navigator.sendBeacon("/_pulse/", body)) pendingView = null;
    } catch { /* Storage or beacon denied by browser privacy settings. */ }
  }

  let analyticsActive;
  function syncAnalytics() {
    const enabled = allowed();
    if (enabled === analyticsActive) return;
    analyticsActive = enabled;
    if (enabled) {
      startGoogleAnalytics();
      setTimeout(pulse, 3000);
      pulseTimer = setInterval(pulse, 60000);
    } else {
      clearInterval(pulseTimer);
      clearAnalytics();
    }
  }

  function showBanner(trigger) {
    openedBy = trigger;
    banner.hidden = false;
    if (trigger) banner.querySelector('[data-cookie-choice="no"]').focus();
  }

  function hideBanner() {
    banner.hidden = true;
    openedBy?.focus();
    openedBy = null;
  }

  settings.forEach(button => {
    button.hidden = false;
    button.addEventListener("click", () => showBanner(button));
  });
  if (privacySignal) {
    banner.querySelector('[data-cookie-choice="yes"]').disabled = true;
    banner.querySelector("[data-cookie-privacy]").hidden = false;
  }
  banner.addEventListener("click", event => {
    const choice = event.target.closest("[data-cookie-choice]")?.dataset.cookieChoice;
    if (!choice || (choice === "yes" && privacySignal)) return;
    document.cookie = cookieName + "=" + choice + "; Path=/; Max-Age=15552000; SameSite=Lax" + secure;
    syncAnalytics();
    hideBanner();
    channel?.postMessage("changed");
  });
  banner.addEventListener("keydown", event => {
    if (event.key === "Escape" && openedBy) hideBanner();
  });
  channel?.addEventListener("message", () => {
    if (readChoice() && !openedBy) hideBanner();
    syncAnalytics();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      const previouslyActive = analyticsActive;
      syncAnalytics();
      if (analyticsActive && previouslyActive) pulse();
    }
  });
  window.addEventListener("pageshow", syncAnalytics);
  if (!readChoice()) showBanner();
  syncAnalytics();
})();
