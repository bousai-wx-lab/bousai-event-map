const MEASUREMENT_ID = "G-EXTP6JCL5Y";
const CONSENT_KEY = "bousai-mikke-analytics-v1";
const PAGE_URL = "https://bousai-wx-lab.github.io/bousai-event-map/";
const PAGE_TITLE = "ぼうさいみっけ | Bousai Event Map";
const COOKIE_DOMAIN = "bousai-wx-lab.github.io";
const COOKIE_PATH = "/bousai-event-map/";
const COOKIE_PREFIX = "bmk";
const DISABLE_KEY = `ga-disable-${MEASUREMENT_ID}`;

function readChoice() {
  try {
    return window.localStorage.getItem(CONSENT_KEY);
  } catch {
    return null;
  }
}

function writeChoice(value) {
  try {
    window.localStorage.setItem(CONSENT_KEY, value);
    return true;
  } catch {
    // Private browsing and browser settings can prevent persistence.
    return false;
  }
}

function gtag() {
  window.dataLayer.push(arguments);
}

function startConsent() {
  const panel = document.getElementById("analytics-consent");
  const settings = document.getElementById("analytics-settings");
  const accept = document.getElementById("analytics-accept");
  const decline = document.getElementById("analytics-decline");
  let choice = readChoice();
  let script = null;

  function loadTag() {
    window[DISABLE_KEY] = false;
    if (script) return;
    window.dataLayer = window.dataLayer || [];
    gtag("consent", "default", {
      analytics_storage: "granted",
      ad_storage: "denied",
      ad_user_data: "denied",
      ad_personalization: "denied",
    });
    // Supply a fixed referrer so the tag has no reason to fall back to document.referrer.
    const page = { page_location: PAGE_URL, page_title: PAGE_TITLE, page_referrer: "about:blank" };
    gtag("set", page);
    gtag("js", new Date());
    gtag("config", MEASUREMENT_ID, {
      ...page,
      send_page_view: true,
      allow_google_signals: false,
      allow_ad_personalization_signals: false,
      cookie_prefix: COOKIE_PREFIX,
      cookie_path: COOKIE_PATH,
      cookie_domain: COOKIE_DOMAIN,
      cookie_expires: 60 * 24 * 60 * 60,
      cookie_update: false,
      cookie_flags: "SameSite=Lax;Secure",
    });
    script = document.createElement("script");
    script.async = true;
    script.src = `https://www.googletagmanager.com/gtag/js?id=${MEASUREMENT_ID}`;
    script.referrerPolicy = "no-referrer";
    document.head.append(script);
  }

  function stopTag(reload) {
    window[DISABLE_KEY] = true;
    if (!script) return;
    script.remove();
    for (const name of [`${COOKIE_PREFIX}_ga`, `${COOKIE_PREFIX}_ga_${MEASUREMENT_ID.slice(2)}`]) {
      document.cookie = `${name}=; Max-Age=0; Path=${COOKIE_PATH}; SameSite=Lax; Secure`;
      document.cookie = `${name}=; Max-Age=0; Path=${COOKIE_PATH}; Domain=${COOKIE_DOMAIN}; SameSite=Lax; Secure`;
    }
    // Drop Google's listeners without sending a cookieless denial ping.
    if (reload) window.location.reload();
  }

  function showPanel() {
    panel.hidden = false;
    settings.setAttribute("aria-expanded", "true");
  }

  function hidePanel() {
    if (panel.contains(document.activeElement)) settings.focus({ preventScroll: true });
    panel.hidden = true;
    settings.setAttribute("aria-expanded", "false");
  }

  function choose(value) {
    choice = value;
    const persisted = writeChoice(value);
    hidePanel();
    if (value === "granted") loadTag();
    else stopTag(persisted);
  }

  accept.addEventListener("click", () => choose("granted"));
  decline.addEventListener("click", () => choose("denied"));
  settings.addEventListener("click", () => {
    showPanel();
    decline.focus({ preventScroll: true });
  });
  panel.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && (choice === "granted" || choice === "denied")) hidePanel();
  });
  window.addEventListener("storage", (event) => {
    if (event.key !== CONSENT_KEY && event.key !== null) return;
    const nextChoice = readChoice();
    if (nextChoice === choice) return;
    choice = nextChoice;
    if (choice === "granted") {
      hidePanel();
      loadTag();
    } else {
      stopTag(true);
      if (choice === "denied") hidePanel();
      else showPanel();
    }
  });

  settings.hidden = false;
  window[DISABLE_KEY] = choice !== "granted";
  if (choice === "granted") loadTag();
  else if (choice !== "denied") showPanel();
}

if (window.location.origin + window.location.pathname === PAGE_URL) startConsent();
