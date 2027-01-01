/* One native port per top-level page. The page port is bound to its
 * GeckoSession, so two lanes can run at once without the tabs API.
 */
(() => {
  if (window.top !== window) {
    return;
  }
  if (window.__chandPageBridge) {
    return;
  }
  window.__chandPageBridge = true;

  let port = null;
  let timer = null;

  function send(id, ok, value, error) {
    if (!port) {
      return;
    }
    const message = { id: id, ok: ok };
    if (ok) {
      message.value = value;
    } else {
      message.error = String(error && error.message ? error.message : error);
    }
    try {
      port.postMessage(message);
    } catch (ignored) {
    }
  }

  function clean(value) {
    if (value === undefined || value === null) {
      return null;
    }
    try {
      return JSON.parse(JSON.stringify(value));
    } catch (error) {
      return String(value);
    }
  }

  async function run(message) {
    const id = message && message.id;
    try {
      const op = message && message.op;
      if (op === "cookies" || op === "clear") {
        // The content script knows its own tab, so the background can read the
        // exact cookie store for this worker instead of the default jar.
        const value = await browser.runtime.sendMessage({ chandCookieOp: op });
        send(id, true, value);
        return;
      }
      let value = (0, eval)(String(message.code || ""));
      if (value && typeof value.then === "function") {
        value = await value;
      }
      send(id, true, clean(value));
    } catch (error) {
      send(id, false, null, error);
    }
  }

  function connect() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    let candidate = null;
    try {
      candidate = browser.runtime.connectNative("chand");
    } catch (error) {
      candidate = null;
    }
    if (!candidate) {
      timer = setTimeout(connect, 500);
      return;
    }
    port = candidate;
    port.onMessage.addListener(run);
    port.onDisconnect.addListener(() => {
      if (port === candidate) {
        port = null;
      }
      timer = setTimeout(connect, 350);
    });
  }

  connect();
})();
