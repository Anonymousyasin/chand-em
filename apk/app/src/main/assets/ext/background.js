/* Bridge between the embedded GeckoView app and the page DOM.
 * The app posts {id, op, lane, ...}; we reply {id, ok, value} or {id, ok:false, error}.
 * Page commands normally travel over the per-session ports opened by page-bridge.js.
 * This background port handles cookies, cleanup and a tabs-based fallback.
 */

let port = null;
let connectTimer = null;

const LANE_DOMAINS = {
  fb: ["facebook.com", "facebook.net", "messenger.com", "fbcdn.net"]
};

function connect() {
  if (connectTimer) {
    clearTimeout(connectTimer);
    connectTimer = null;
  }
  let candidate = null;
  try {
    candidate = browser.runtime.connectNative("chand");
  } catch (error) {
    candidate = null;
  }
  if (!candidate) {
    connectTimer = setTimeout(connect, 600);
    return;
  }
  port = candidate;
  port.onMessage.addListener(handleCommand);
  port.onDisconnect.addListener(() => {
    if (port === candidate) {
      port = null;
    }
    connectTimer = setTimeout(connect, 600);
  });
}

function reply(id, value) {
  if (!port) {
    return;
  }
  try {
    port.postMessage({ id: id, ok: true, value: value === undefined ? null : value });
  } catch (error) {
    // The Java side will time out.
  }
}

function fail(id, error) {
  if (!port) {
    return;
  }
  try {
    port.postMessage({ id: id, ok: false, error: String(error && error.message ? error.message : error) });
  } catch (ignored) {
  }
}

function laneFor(message) {
  return "fb";
}

function laneDomains(lane) {
  return LANE_DOMAINS[lane] || LANE_DOMAINS.fb;
}

function domainMatches(domain, base) {
  const host = String(domain || "").replace(/^\./, "").toLowerCase();
  return host === base || host.endsWith("." + base);
}

function cookieForLane(cookie, lane) {
  return laneDomains(lane).some((base) => domainMatches(cookie.domain, base));
}

function cookieUrl(cookie) {
  const host = String(cookie.domain || "").replace(/^\./, "");
  const path = cookie.path || "/";
  return (cookie.secure ? "https://" : "http://") + host + path;
}

async function cookiesFor(lane, storeId) {
  const query = storeId ? { storeId: storeId } : {};
  const cookies = await browser.cookies.getAll(query);
  return (cookies || []).filter((cookie) => cookieForLane(cookie, lane));
}

async function clearLane(lane, storeId) {
  const cookies = await cookiesFor(lane, storeId);
  let removed = 0;
  for (const cookie of cookies) {
    try {
      const details = {
        url: cookieUrl(cookie),
        name: cookie.name
      };
      if (storeId || cookie.storeId) {
        details.storeId = storeId || cookie.storeId;
      }
      await browser.cookies.remove(details);
      removed += 1;
    } catch (error) {
      // Keep clearing the rest.
    }
  }
  return removed;
}

/* Content scripts call this so their own tab's cookieStoreId is used. */
browser.runtime.onMessage.addListener((message, sender) => {
  if (!message || !message.chandCookieOp) {
    return undefined;
  }
  const tab = sender && sender.tab;
  // GeckoView embeds one cookie jar and may omit tab.cookieStoreId; query the
  // default store instead of rejecting the page-bridge cookie request.
  const storeId = tab && tab.cookieStoreId;
  if (message.chandCookieOp === "cookies") {
    return cookiesFor("fb", storeId).then((cookies) => cookies.map((cookie) => ({
      name: cookie.name,
      value: cookie.value,
      domain: cookie.domain,
      path: cookie.path,
      secure: cookie.secure,
      httpOnly: cookie.httpOnly,
      session: cookie.session,
      expirationDate: cookie.expirationDate
    })));
  }
  if (message.chandCookieOp === "clear") {
    return clearLane("fb", storeId);
  }
  return Promise.reject(new Error("unknown cookie op"));
});

async function handleCommand(message) {
  const id = message && message.id;
  const op = message && message.op;
  const lane = laneFor(message);
  try {
    if (op === "exec") {
      throw new Error("exec requires a page bridge");
    }
    if (op === "cookies") {
      const cookies = await cookiesFor(lane);
      reply(id, cookies.map((cookie) => ({
        name: cookie.name,
        value: cookie.value,
        domain: cookie.domain,
        path: cookie.path,
        secure: cookie.secure,
        httpOnly: cookie.httpOnly,
        session: cookie.session,
        expirationDate: cookie.expirationDate
      })));
      return;
    }
    if (op === "clear") {
      reply(id, await clearLane(lane));
      return;
    }
    if (op === "diag") {
      let tabs = [];
      try {
        tabs = await browser.tabs.query({});
      } catch (error) {
        tabs = [];
      }
      reply(id, {
        tabs: tabs.length,
        ids: tabs.map((tab) => tab.id),
        urls: tabs.map((tab) => tab.url || "")
      });
      return;
    }
    throw new Error("unknown op: " + op);
  } catch (error) {
    fail(id, error);
  }
}

/* Drop images, fonts and media: the forms are text + CSS and this is the
 * biggest page-load win on a phone connection. */
try {
  browser.webRequest.onBeforeRequest.addListener(
    function () {
      return { cancel: true };
    },
    { urls: ["<all_urls>"], types: ["image", "font", "media"] },
    ["blocking"]
  );
} catch (error) {
  // Without blocking support the tool still works, just slower.
}

connect();
