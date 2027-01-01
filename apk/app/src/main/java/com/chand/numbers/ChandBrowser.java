package com.chand.numbers;

import android.app.Activity;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewParent;
import android.widget.FrameLayout;

import org.json.JSONArray;
import org.json.JSONObject;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoSessionSettings;
import org.mozilla.geckoview.GeckoView;
import org.mozilla.geckoview.WebExtension;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Turns GeckoView plus the bundled WebExtension into small, WebDriver-shaped
 * command pipes. One GeckoSession (and one bridge port) exists per Facebook
 * worker lane, so several signups can run at the same time with isolated
 * cookie jars.
 */
public final class ChandBrowser {

    private static final String EXT_URI = "resource://android/assets/ext/";
    private static final String EXT_ID = "chand@yasin.local";
    private static final String NATIVE_APP = "chand";

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final AtomicInteger SEQ = new AtomicInteger(1);
    private static final Map<Integer, Pending> PENDING = new ConcurrentHashMap<>();
    private static final Map<String, Lane> LANES = new ConcurrentHashMap<>();
    private static final AtomicInteger UA_TURN = new AtomicInteger(0);
    private static final String[] DESKTOP_UAS = {
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:153.0) Gecko/20100101 Firefox/153.0",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:153.0) Gecko/20100101 Firefox/153.0",
        "Mozilla/5.0 (X11; Linux x86_64; rv:153.0) Gecko/20100101 Firefox/153.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) Gecko/20100101 Firefox/152.0",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:152.0) Gecko/20100101 Firefox/152.0"
    };

    private static GeckoRuntime runtime;
    private static final Map<String, GeckoView> VIEWS = new ConcurrentHashMap<>();
    private static final Map<String, FrameLayout> VISIBLE_HOSTS = new ConcurrentHashMap<>();
    private static volatile Activity hostActivity;
    private static volatile ViewGroup laneHost;
    private static volatile boolean visibleMode = false;
    private static volatile WebExtension extension;
    private static volatile WebExtension.Port controlPort;
    private static volatile CountDownLatch controlLatch = new CountDownLatch(1);
    private static volatile boolean installStarted = false;

    private ChandBrowser() {
    }

    private static final class Lane {
        final String key;
        volatile GeckoSession session;
        volatile boolean open = false;
        volatile boolean crashed = false;
        volatile String url = "about:blank";
        volatile WebExtension.Port port;
        volatile CountDownLatch portLatch = new CountDownLatch(1);
        volatile boolean pageStarted = false;

        Lane(String key) {
            this.key = key;
        }
    }

    private static final class Pending {
        final String lane;
        final CountDownLatch latch = new CountDownLatch(1);
        volatile Object response;
        volatile String error;

        Pending(String lane) {
            this.lane = lane;
        }
    }

    private static final WebExtension.MessageDelegate BACKGROUND_DELEGATE =
            new WebExtension.MessageDelegate() {
                @Override
                public void onConnect(WebExtension.Port connected) {
                    if (connected == null || connected.sender == null
                            || connected.sender.session != null) {
                        return;
                    }
                    controlPort = connected;
                    controlLatch.countDown();
                    connected.setDelegate(new WebExtension.PortDelegate() {
                        @Override
                        public void onPortMessage(Object message, WebExtension.Port source) {
                            finishPortMessage(message);
                        }

                        @Override
                        public void onDisconnect(WebExtension.Port source) {
                            if (controlPort == source) {
                                controlPort = null;
                                controlLatch = new CountDownLatch(1);
                            }
                            failPending(null);
                            AppBridge.log("[!] extension control bridge disconnected\n");
                        }
                    });
                    AppBridge.state("Embedded engine ready");
                    AppBridge.log("[*] engine ready\n");
                }
            };

    private static final WebExtension.MessageDelegate PAGE_DELEGATE =
            new WebExtension.MessageDelegate() {
                @Override
                public void onConnect(WebExtension.Port connected) {
                    if (connected == null || connected.sender == null
                            || connected.sender.session == null) {
                        return;
                    }
                    final Lane lane = laneForSession(connected.sender.session);
                    if (lane == null) {
                        return;
                    }
                    lane.port = connected;
                    lane.portLatch.countDown();
                    connected.setDelegate(new WebExtension.PortDelegate() {
                        @Override
                        public void onPortMessage(Object message, WebExtension.Port source) {
                            finishPortMessage(message);
                        }

                        @Override
                        public void onDisconnect(WebExtension.Port source) {
                            if (lane.port == source) {
                                lane.port = null;
                                lane.portLatch = new CountDownLatch(1);
                                failPending(lane.key);
                            }
                        }
                    });
                }
            };

    public static void attach(Activity activity, GeckoView facebookView) {
        final Context app = activity.getApplicationContext();
        hostActivity = activity;
        if (facebookView != null) {
            VIEWS.put("fb0", facebookView);
            ViewParent parent = facebookView.getParent();
            if (parent instanceof ViewGroup) {
                laneHost = (ViewGroup) parent;
            }
        }
        MAIN.post(() -> {
            try {
                if (runtime == null) {
                    GeckoRuntimeSettings settings = new GeckoRuntimeSettings.Builder()
                            .consoleOutput(false)
                            .remoteDebuggingEnabled(false)
                            .aboutConfigEnabled(false)
                            .javaScriptEnabled(true)
                            .webFontsEnabled(false)
                            .build();
                    runtime = GeckoRuntime.create(app, settings);
                }
                Lane facebook = ensureLaneOnMain("fb0");
                if (facebookView != null && facebook.session != null
                        && facebookView.getSession() != facebook.session) {
                    facebookView.setSession(facebook.session);
                }
                installExtension();
                syncVisibleViewsOnMain();
            } catch (Throwable error) {
                AppBridge.log("[!] engine init failed: " + error + "\n");
            }
        });
    }

    // ------------------------------------------------------------------ visible mode
    /** Toggle live worker screens. Existing GeckoView sessions are reparented, never recreated. */
    public static void setVisibleMode(boolean visible) {
        visibleMode = visible;
        MAIN.post(ChandBrowser::syncVisibleViewsOnMain);
    }

    public static void bindVisibleHost(String laneKey, FrameLayout host) {
        if (laneKey == null || host == null) {
            return;
        }
        VISIBLE_HOSTS.put(laneKey, host);
        Runnable place = () -> placeLaneViewOnMain(laneKey);
        if (Looper.myLooper() == Looper.getMainLooper()) {
            place.run();
        } else {
            MAIN.post(place);
        }
    }

    public static void clearVisibleHosts() {
        VISIBLE_HOSTS.clear();
        Runnable sync = ChandBrowser::syncVisibleViewsOnMain;
        if (Looper.myLooper() == Looper.getMainLooper()) {
            sync.run();
        } else {
            MAIN.post(sync);
        }
    }

    public static String[] laneKeys() {
        List<String> keys = new ArrayList<>(LANES.keySet());
        Collections.sort(keys);
        return keys.toArray(new String[0]);
    }

    private static void syncVisibleViewsOnMain() {
        for (String key : laneKeys()) {
            placeLaneViewOnMain(key);
        }
    }

    private static void detachFromParent(View view) {
        ViewParent parent = view.getParent();
        if (parent instanceof ViewGroup) {
            try {
                ((ViewGroup) parent).removeView(view);
            } catch (Throwable ignored) {
            }
        }
    }

    private static GeckoView ensureLaneView(String key) {
        GeckoView view = VIEWS.get(key);
        if (view != null) {
            return view;
        }
        Activity activity = hostActivity;
        if (activity == null) {
            return null;
        }
        try {
            GeckoView created = new GeckoView(activity);
            created.setLayoutParams(new FrameLayout.LayoutParams(8, 8));
            created.setAlpha(0.02f);
            VIEWS.put(key, created);
            return created;
        } catch (Throwable error) {
            AppBridge.log("[!] lane view create failed (" + key + "): " + error + "\n");
            return null;
        }
    }

    private static void placeLaneViewOnMain(String key) {
        Lane lane = LANES.get(key);
        if (lane == null || lane.session == null) {
            return;
        }
        GeckoView view = ensureLaneView(key);
        if (view == null) {
            return;
        }
        FrameLayout visibleHost = visibleMode ? VISIBLE_HOSTS.get(key) : null;
        ViewGroup target = visibleHost != null ? visibleHost : laneHost;
        if (target == null) {
            return;
        }
        boolean shown = visibleHost != null;
        FrameLayout.LayoutParams want = shown
                ? new FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT)
                : new FrameLayout.LayoutParams(8, 8, Gravity.END | Gravity.BOTTOM);
        if (view.getParent() == target) {
            view.setLayoutParams(want);
            view.setAlpha(shown ? 1f : 0.02f);
            view.setVisibility(View.VISIBLE);
            if (view.getSession() != lane.session) {
                view.setSession(lane.session);
            }
            return;
        }
        detachFromParent(view);
        try {
            view.setLayoutParams(want);
            view.setAlpha(shown ? 1f : 0.02f);
            view.setVisibility(View.VISIBLE);
            target.addView(view);
            if (view.getSession() != lane.session) {
                view.setSession(lane.session);
            }
        } catch (Throwable error) {
            AppBridge.log("[!] lane attach failed (" + key + "): " + error + "\n");
            detachFromParent(view);
            if (shown && laneHost != null) {
                try {
                    view.setLayoutParams(new FrameLayout.LayoutParams(
                            8, 8, Gravity.END | Gravity.BOTTOM));
                    view.setAlpha(0.02f);
                    laneHost.addView(view);
                    if (view.getSession() != lane.session) {
                        view.setSession(lane.session);
                    }
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static Lane laneForSession(GeckoSession target) {
        for (Lane lane : LANES.values()) {
            if (lane.session == target) {
                return lane;
            }
        }
        return null;
    }

    private static Lane ensureLaneOnMain(String key) {
        Lane lane = LANES.get(key);
        if (lane == null) {
            lane = new Lane(key);
            Lane existing = LANES.putIfAbsent(key, lane);
            if (existing != null) {
                lane = existing;
            }
        }
        ensureSessionOnMain(lane);
        return lane;
    }

    private static void ensureSessionOnMain(Lane lane) {
        if (runtime == null) {
            throw new RuntimeException("GeckoRuntime not ready");
        }
        if (lane.session != null && lane.open && !lane.crashed) {
            return;
        }
        try {
            if (lane.session != null) {
                try {
                    lane.session.setActive(false);
                } catch (Throwable ignored) {
                }
                try {
                    lane.session.close();
                } catch (Throwable ignored) {
                }
            }
        } finally {
            lane.session = null;
            lane.open = false;
            lane.port = null;
            lane.portLatch = new CountDownLatch(1);
        }

        GeckoSessionSettings settings = new GeckoSessionSettings.Builder()
                .contextId("chand-" + lane.key)
                .userAgentMode(GeckoSessionSettings.USER_AGENT_MODE_DESKTOP)
                .userAgentOverride(DESKTOP_UAS[Math.abs(UA_TURN.getAndIncrement()) % DESKTOP_UAS.length])
                .viewportMode(GeckoSessionSettings.VIEWPORT_MODE_DESKTOP)
                .suspendMediaWhenInactive(false)
                .build();
        GeckoSession fresh = new GeckoSession(settings);
        fresh.setContentDelegate(new GeckoSession.ContentDelegate() {
            @Override
            public void onCrash(GeckoSession crashedSession) {
                lane.crashed = true;
                lane.open = false;
                lane.port = null;
                lane.portLatch = new CountDownLatch(1);
                AppBridge.log("[!] browser content process crashed (" + lane.key + ")\n");
            }

            @Override
            public void onKill(GeckoSession killedSession) {
                lane.crashed = true;
                lane.open = false;
                lane.port = null;
                lane.portLatch = new CountDownLatch(1);
            }
        });
        fresh.setNavigationDelegate(new GeckoSession.NavigationDelegate() {
            @Override
            public void onLocationChange(
                    GeckoSession changed,
                    String url,
                    List<GeckoSession.PermissionDelegate.ContentPermission> permissions,
                    Boolean hasUserGesture) {
                if (url != null && !url.isEmpty()) {
                    lane.url = url;
                }
            }
        });
        fresh.setProgressDelegate(new GeckoSession.ProgressDelegate() {
            @Override
            public void onPageStart(GeckoSession progressSession, String url) {
                lane.pageStarted = true;
                // A new document gets a new page port. Drop the previous one
                // so commands wait for the content script instead of posting
                // into a destroyed context.
                if (lane.port != null) {
                    lane.port = null;
                    lane.portLatch = new CountDownLatch(1);
                    failPending(lane.key);
                }
            }

            @Override
            public void onPageStop(GeckoSession progressSession, boolean success) {
            }
        });
        fresh.open(runtime);
        fresh.setActive(true);
        try {
            fresh.setPriorityHint(GeckoSession.PRIORITY_HIGH);
        } catch (Throwable ignored) {
        }
        lane.session = fresh;
        lane.open = true;
        lane.crashed = false;
        lane.url = "about:blank";
        placeLaneViewOnMain(lane.key);
        bindSessionToExtension(lane);
    }

    private static void installExtension() {
        if (runtime == null || installStarted) {
            return;
        }
        installStarted = true;
        runtime.getWebExtensionController()
                .ensureBuiltIn(EXT_URI, EXT_ID)
                .accept(installed -> {
                    if (installed == null) {
                        installStarted = false;
                        AppBridge.log("[!] extension install returned null\n");
                        return;
                    }
                    extension = installed;
                    installed.setMessageDelegate(BACKGROUND_DELEGATE, NATIVE_APP);
                    for (Lane lane : LANES.values()) {
                        bindSessionToExtension(lane);
                    }
                }, error -> {
                    installStarted = false;
                    AppBridge.log("[!] extension install failed: " + error + "\n");
                    MAIN.postDelayed(ChandBrowser::installExtension, 2500);
                });
    }

    private static void bindSessionToExtension(Lane lane) {
        WebExtension active = extension;
        GeckoSession session = lane.session;
        if (active == null || session == null || !lane.open) {
            return;
        }
        MAIN.post(() -> {
            try {
                session.getWebExtensionController()
                        .setMessageDelegate(active, PAGE_DELEGATE, NATIVE_APP);
                runtime.getWebExtensionController().setTabActive(session, true);
            } catch (Throwable error) {
                AppBridge.log("[!] lane " + lane.key + " registration failed: " + error + "\n");
            }
        });
    }

    public static boolean awaitReady(long timeoutMs) {
        try {
            CountDownLatch latch = controlLatch;
            return latch.await(timeoutMs, TimeUnit.MILLISECONDS) && controlPort != null;
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            return false;
        }
    }

    public static boolean alive(String laneKey) {
        Lane lane = lane(laneKey);
        return runtime != null && controlPort != null && lane != null && lane.session != null
                && lane.open && !lane.crashed;
    }

    public static boolean alive() {
        return alive("fb0");
    }

    private static Lane lane(String key) {
        return LANES.get(key == null || key.isEmpty() ? "fb0" : key);
    }

    public static void navigate(String laneKey, String url) {
        if (url == null || url.isEmpty()) {
            return;
        }
        final String key = laneKey == null || laneKey.isEmpty() ? "fb0" : laneKey;
        MAIN.post(() -> {
            try {
                Lane lane = LANES.get(key);
                if (lane == null) {
                    lane = ensureLaneOnMain(key);
                }
                ensureSessionOnMain(lane);
                if (lane.session == null) {
                    return;
                }
                lane.pageStarted = false;
                lane.url = url;
                lane.session.setActive(true);
                lane.session.loadUri(url);
                retryLoad(lane, 0);
            } catch (Throwable error) {
                AppBridge.log("[!] navigate failed (" + key + "): " + error + "\n");
            }
        });
    }

    private static void retryLoad(Lane lane, int tries) {
        if (tries >= 6) {
            return;
        }
        MAIN.postDelayed(() -> {
            if (lane.pageStarted || lane.session == null) {
                return;
            }
            try {
                lane.session.setActive(true);
                lane.session.loadUri(lane.url);
                AppBridge.log("[!] load did not start (" + lane.key + "), retrying ("
                        + (tries + 1) + ")\n");
            } catch (Throwable ignored) {
            }
            retryLoad(lane, tries + 1);
        }, 3500);
    }

    /** Re-assert sessions while the app is backgrounded so loads keep running. */
    public static void keepActive() {
        MAIN.post(() -> {
            for (Lane lane : LANES.values()) {
                try {
                    if (lane.session != null && lane.open && !lane.crashed) {
                        lane.session.setActive(true);
                        GeckoView view = VIEWS.get(lane.key);
                        if (view != null && view.getSession() != lane.session) {
                            view.setSession(lane.session);
                        }
                    }
                } catch (Throwable ignored) {
                }
            }
        });
    }

    public static String url(String laneKey) {
        Lane lane = lane(laneKey);
        return lane == null ? "" : lane.url;
    }

    public static String url() {
        return url("fb0");
    }

    public static void clearCookies(String laneKey) {
        reset(laneKey);
    }

    public static void clearCookies() {
        clearCookies("fb0");
    }

    /** Close the lane session, wipe its context storage, then open a fresh one. */
    public static void reset(String laneKey) {
        final String key = laneKey == null || laneKey.isEmpty() ? "fb0" : laneKey;
        final CountDownLatch done = new CountDownLatch(1);
        MAIN.post(() -> {
            try {
                Lane lane = LANES.get(key);
                if (lane == null) {
                    lane = ensureLaneOnMain(key);
                }
                closeLaneSession(lane);
                final Lane target = lane;
                if (runtime == null) {
                    ensureSessionOnMain(target);
                    done.countDown();
                    return;
                }
                // StorageController is the only reliable way to empty a context
                // before a session exists; doing it while open lets pages race
                // the wipe and re-write their old cookies. The call is
                // fire-and-forget, so give Gecko a moment to process the close
                // and the context wipe before a fresh session opens on the
                // same context id.
                runtime.getStorageController().clearDataForSessionContext("chand-" + key);
                MAIN.postDelayed(() -> {
                    try {
                        ensureSessionOnMain(target);
                    } catch (Throwable error) {
                        AppBridge.log("[!] lane " + key + " reopen failed: " + error + "\n");
                    } finally {
                        done.countDown();
                    }
                }, 700);
            } catch (Throwable error) {
                AppBridge.log("[!] reset failed (" + key + "): " + error + "\n");
                done.countDown();
            }
        });
        try {
            if (!done.await(20, TimeUnit.SECONDS)) {
                AppBridge.log("[!] reset timeout (" + key + ")\n");
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
        }
    }

    private static void closeLaneSession(Lane lane) {
        try {
            if (lane.session != null) {
                try {
                    lane.session.setActive(false);
                } catch (Throwable ignored) {
                }
                try {
                    lane.session.close();
                } catch (Throwable ignored) {
                }
            }
        } finally {
            lane.session = null;
            lane.open = false;
            lane.crashed = false;
            lane.port = null;
            lane.portLatch = new CountDownLatch(1);
            lane.url = "about:blank";
            failPending(lane.key);
        }
    }

    public static void reset() {
        reset("fb0");
    }

    public static String cookies(String laneKey) {
        String key = laneKey == null || laneKey.isEmpty() ? "fb0" : laneKey;
        JSONObject payload = new JSONObject();
        try {
            payload.put("lane", key);
        } catch (Exception ignored) {
        }
        WebExtension.Port pagePort = portForLane(key, 8000);
        if (pagePort == null) {
            throw new RuntimeException("lane page bridge not ready: " + key);
        }
        Object value = command(pagePort, "cookies", null, payload, 30000, key);
        if (value == null || value == JSONObject.NULL) {
            return "[]";
        }
        if (value instanceof JSONArray) {
            return value.toString();
        }
        if (value instanceof Collection) {
            return new JSONArray((Collection<?>) value).toString();
        }
        String text = String.valueOf(value).trim();
        return text.startsWith("[") ? text : "[]";
    }

    public static String cookies() {
        return cookies("fb0");
    }

    /** Ask the extension what it can see; surfaced in the app log while testing. */
    public static String diag() {
        JSONObject payload = new JSONObject();
        JSONArray lanes = new JSONArray();
        try {
            for (Lane lane : LANES.values()) {
                JSONObject item = new JSONObject();
                item.put("key", lane.key);
                item.put("url", lane.url);
                item.put("open", lane.open);
                item.put("port", lane.port != null);
                lanes.put(item);
            }
            payload.put("lanes", lanes);
        } catch (Exception ignored) {
        }
        Object value = command(controlPort, "diag", null, payload, 15000, null);
        return jsonText(value);
    }

    public static String exec(String laneKey, String code, String argsJson, long timeoutMs) {
        return exec(laneKey, code, argsJson, timeoutMs, false);
    }

    public static String exec(String laneKey, String code, String argsJson,
                              long timeoutMs, boolean async) {
        final String key = laneKey == null || laneKey.isEmpty() ? "fb0" : laneKey;
        String args = (argsJson == null || argsJson.trim().isEmpty()) ? "[]" : argsJson;
        String wrapped;
        if (async) {
            wrapped = "new Promise(function(resolve,reject){try{(function(){ " + code
                    + "\n }).apply(null, (" + args + ").concat([resolve]));}"
                    + "catch(e){reject(new Error(String(e)));}})";
        } else {
            wrapped = "(function(__args){ " + code + "\n }).apply(null, " + args + ")";
        }
        JSONObject payload = new JSONObject();
        try {
            payload.put("code", wrapped);
        } catch (Exception error) {
            throw new RuntimeException("bad script payload");
        }
        long waitMs = Math.min(Math.max(4000, timeoutMs), 30000);
        WebExtension.Port pagePort = portForLane(key, waitMs);
        if (pagePort == null) {
            throw new RuntimeException("lane page bridge not ready: " + key);
        }
        Object value = command(pagePort, "exec", wrapped, payload, timeoutMs, key);
        return jsonText(value);
    }

    public static String exec(String code, String argsJson, long timeoutMs) {
        return exec("fb0", code, argsJson, timeoutMs, false);
    }

    public static String exec(String code, String argsJson, long timeoutMs, boolean async) {
        return exec("fb0", code, argsJson, timeoutMs, async);
    }

    private static WebExtension.Port portForLane(String key, long timeoutMs) {
        Lane lane = lane(key);
        if (lane == null) {
            throw new RuntimeException("unknown lane: " + key);
        }
        if (lane.port != null) {
            return lane.port;
        }
        try {
            CountDownLatch latch = lane.portLatch;
            if (latch.getCount() == 0) {
                lane.portLatch = new CountDownLatch(1);
                latch = lane.portLatch;
            }
            latch.await(Math.max(1000, timeoutMs), TimeUnit.MILLISECONDS);
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new RuntimeException("engine interrupted");
        }
        return lane.port;
    }

    private static void finishPortMessage(Object message) {
        if (!(message instanceof JSONObject)) {
            return;
        }
        JSONObject payload = (JSONObject) message;
        int id = payload.optInt("id", -1);
        Pending pending = PENDING.remove(id);
        if (pending == null) {
            return;
        }
        pending.response = payload.opt("value");
        if (!payload.optBoolean("ok", true)) {
            pending.error = payload.optString("error", "engine command failed");
        }
        pending.latch.countDown();
    }

    private static void failPending(String laneKey) {
        PENDING.forEach((id, pending) -> {
            if (laneKey == null || laneKey.equals(pending.lane)) {
                PENDING.remove(id);
                pending.error = "extension bridge disconnected";
                pending.latch.countDown();
            }
        });
    }

    private static Object command(WebExtension.Port target, String op, String code,
                                  JSONObject payload, long timeoutMs, String laneKey) {
        WebExtension.Port active = target;
        if (active == null) {
            throw new RuntimeException("browser engine is not ready");
        }
        final int id = SEQ.incrementAndGet();
        Pending pending = new Pending(laneKey);
        PENDING.put(id, pending);
        JSONObject message = new JSONObject();
        try {
            message.put("id", id);
            message.put("op", op);
            if (laneKey != null) {
                message.put("lane", laneKey);
            }
            if (payload != null) {
                if (payload.has("lane") && laneKey == null) {
                    message.put("lane", payload.get("lane"));
                }
                if (payload.has("code")) {
                    message.put("code", payload.get("code"));
                }
            }
        } catch (Exception error) {
            PENDING.remove(id);
            throw new RuntimeException("bad command payload");
        }
        MAIN.post(() -> {
            try {
                active.postMessage(message);
            } catch (Throwable error) {
                Pending current = PENDING.remove(id);
                if (current != null) {
                    current.error = "post failed: " + error.getMessage();
                    current.latch.countDown();
                }
            }
        });
        try {
            if (!pending.latch.await(Math.max(1000, timeoutMs), TimeUnit.MILLISECONDS)) {
                PENDING.remove(id);
                throw new RuntimeException("engine timeout");
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            PENDING.remove(id);
            throw new RuntimeException("engine interrupted");
        }
        if (pending.error != null) {
            throw new RuntimeException(pending.error);
        }
        return pending.response;
    }

    private static String jsonText(Object value) {
        if (value == null || value == JSONObject.NULL) {
            return "null";
        }
        if (value instanceof String) {
            return JSONObject.quote((String) value);
        }
        if (value instanceof Boolean || value instanceof Number) {
            return String.valueOf(value);
        }
        if (value instanceof JSONArray || value instanceof JSONObject) {
            return value.toString();
        }
        if (value instanceof Collection) {
            return new JSONArray((Collection<?>) value).toString();
        }
        if (value instanceof Map) {
            return new JSONObject((Map<?, ?>) value).toString();
        }
        return JSONObject.quote(String.valueOf(value));
    }
}
