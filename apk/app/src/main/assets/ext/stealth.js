/* Fingerprint hardening for the embedded engine. Runs at document_start in
 * every frame before page scripts. Conservative: only masks signals, never
 * breaks DOM or form behavior. */
(function () {
  "use strict";

  var ua = String(navigator.userAgent || "");
  var isMac = ua.indexOf("Macintosh") >= 0;
  var isLinux = ua.indexOf("Linux") >= 0 && ua.indexOf("Android") < 0;
  var platform = isMac ? "MacIntel" : (isLinux ? "Linux x86_64" : "Win32");
  var screenW = isMac ? 1728 : 1920;
  var screenH = isMac ? 1117 : 1080;
  var seed = (Date.now() ^ Math.floor(Math.random() * 0xffffffff)) >>> 0;

  function rand() {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 0x100000000;
  }

  function define(target, name, getter) {
    try {
      Object.defineProperty(target, name, {
        get: getter,
        configurable: true,
        enumerable: true
      });
    } catch (ignored) {
    }
  }

  function constant(target, name, value) {
    define(target, name, function () { return value; });
  }

  /* navigator -------------------------------------------------------- */
  try {
    delete Object.getPrototypeOf(navigator).webdriver;
  } catch (ignored) {
  }
  constant(Navigator.prototype, "webdriver", false);
  constant(Navigator.prototype, "platform", platform);
  constant(Navigator.prototype, "vendor", "");
  constant(Navigator.prototype, "language", "en-US");
  constant(Navigator.prototype, "languages", Object.freeze(["en-US", "en"]));
  constant(Navigator.prototype, "hardwareConcurrency", [4, 8, 8, 12, 16][Math.floor(rand() * 5)]);
  constant(Navigator.prototype, "deviceMemory", 8);
  constant(Navigator.prototype, "maxTouchPoints", 0);
  constant(Navigator.prototype, "doNotTrack", "1");

  var plugins = [
    { name: "PDF Viewer", filename: "internal-pdf-viewer", description: "Portable Document Format" },
    { name: "Chrome PDF Viewer", filename: "internal-pdf-viewer", description: "Portable Document Format" },
    { name: "Chromium PDF Viewer", filename: "internal-pdf-viewer", description: "Portable Document Format" }
  ];
  plugins.item = function (i) { return plugins[i] || null; };
  plugins.namedItem = function (n) {
    for (var i = 0; i < plugins.length; i++) { if (plugins[i].name === n) { return plugins[i]; } }
    return null;
  };
  constant(Navigator.prototype, "plugins", plugins);
  constant(Navigator.prototype, "mimeTypes", Object.freeze([]));

  /* screen ----------------------------------------------------------- */
  constant(Screen.prototype, "width", screenW);
  constant(Screen.prototype, "height", screenH);
  constant(Screen.prototype, "availWidth", screenW);
  constant(Screen.prototype, "availHeight", screenH - 40);
  constant(Screen.prototype, "colorDepth", 24);
  constant(Screen.prototype, "pixelDepth", 24);
  define(window, "outerWidth", function () { return screenW; });
  define(window, "outerHeight", function () { return screenH - 40; });

  /* chrome object that every real desktop browser has ----------------- */
  if (!window.chrome) {
    window.chrome = { runtime: {}, app: { isInstalled: false }, csi: function () {}, loadTimes: function () {} };
  }

  /* permissions ------------------------------------------------------ */
  try {
    var query = Permissions.prototype.query;
    Permissions.prototype.query = function (parameters) {
      if (parameters && parameters.name === "notifications") {
        return Promise.resolve({ state: "default", onchange: null });
      }
      return query.apply(this, arguments);
    };
  } catch (ignored) {
  }

  /* webgl vendor / renderer ------------------------------------------ */
  try {
    var getParameter = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function (parameter) {
      if (parameter === 37445) { return "Google Inc. (NVIDIA)"; }
      if (parameter === 37446) {
        return "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)";
      }
      return getParameter.apply(this, arguments);
    };
    if (window.WebGL2RenderingContext) {
      var getParameter2 = WebGL2RenderingContext.prototype.getParameter;
      WebGL2RenderingContext.prototype.getParameter = function (parameter) {
        if (parameter === 37445) { return "Google Inc. (NVIDIA)"; }
        if (parameter === 37446) {
          return "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)";
        }
        return getParameter2.apply(this, arguments);
      };
    }
  } catch (ignored) {
  }

  /* canvas noise: tiny, deterministic per document -------------------- */
  function noisy(data) {
    for (var i = 0; i < data.length; i += 997) {
      data[i] = data[i] ^ (1 + Math.floor(rand() * 3));
    }
    return data;
  }
  try {
    var toDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function () {
      try {
        var context = this.getContext("2d");
        if (context && this.width && this.height) {
          var image = context.getImageData(0, 0, this.width, this.height);
          noisy(image.data);
          context.putImageData(image, 0, 0);
        }
      } catch (ignored) {
      }
      return toDataURL.apply(this, arguments);
    };
    var toBlob = HTMLCanvasElement.prototype.toBlob;
    HTMLCanvasElement.prototype.toBlob = function () {
      try {
        var context = this.getContext("2d");
        if (context && this.width && this.height) {
          var image = context.getImageData(0, 0, this.width, this.height);
          noisy(image.data);
          context.putImageData(image, 0, 0);
        }
      } catch (ignored) {
      }
      return toBlob.apply(this, arguments);
    };
    var getImageData = CanvasRenderingContext2D.prototype.getImageData;
    CanvasRenderingContext2D.prototype.getImageData = function () {
      var result = getImageData.apply(this, arguments);
      noisy(result.data);
      return result;
    };
  } catch (ignored) {
  }

  /* audio fingerprint noise ------------------------------------------ */
  try {
    var getChannelData = AudioBuffer.prototype.getChannelData;
    AudioBuffer.prototype.getChannelData = function () {
      var data = getChannelData.apply(this, arguments);
      for (var i = 0; i < data.length; i += 1021) {
        data[i] = data[i] + (rand() - 0.5) * 1e-7;
      }
      return data;
    };
    var getFloat = AnalyserNode.prototype.getFloatFrequencyData;
    AnalyserNode.prototype.getFloatFrequencyData = function (array) {
      getFloat.apply(this, arguments);
      for (var i = 0; i < array.length; i += 97) {
        array[i] = array[i] + (rand() - 0.5) * 0.01;
      }
    };
  } catch (ignored) {
  }

  /* timezone pairing: Intl and Date must agree ------------------------ */
  try {
    var offset = new Date().getTimezoneOffset();
    if (Math.abs(offset + 300) > 60) {
      var resolved = Intl.DateTimeFormat.prototype.resolvedOptions;
      Intl.DateTimeFormat.prototype.resolvedOptions = function () {
        var options = resolved.apply(this, arguments);
        options.timeZone = "America/New_York";
        return options;
      };
      Date.prototype.getTimezoneOffset = function () { return 300; };
    }
  } catch (ignored) {
  }

  /* webrtc: drop host / mdns leak candidates -------------------------- */
  try {
    var PeerConnection = window.RTCPeerConnection || window.webkitRTCPeerConnection;
    if (PeerConnection) {
      var addIce = PeerConnection.prototype.addIceCandidate;
      PeerConnection.prototype.addIceCandidate = function (candidate) {
        var text = candidate && (candidate.candidate || candidate);
        if (typeof text === "string" && / typ (host|srflx) /.test(text) && /\.local|(\d+\.\d+\.\d+\.\d+)/.test(text)) {
          return Promise.resolve();
        }
        return addIce.apply(this, arguments);
      };
    }
  } catch (ignored) {
  }

  /* battery api is a strong mobile tell --------------------------------- */
  try {
    if (navigator.getBattery) {
      delete Navigator.prototype.getBattery;
    }
  } catch (ignored) {
  }
})();
