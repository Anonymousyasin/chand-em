package com.chand.numbers;

import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.lang.ref.WeakReference;

/** Small UI bus shared by the Python worker, the browser bridge and the activity. */
public final class AppBridge {

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final StringBuilder LOG = new StringBuilder();
    private static final int LOG_LIMIT = 120000;

    private static WeakReference<MainActivity> activity;
    private static Context appContext;
    private static volatile boolean running = false;
    private static volatile boolean stop = false;
    private static boolean flushPosted = false;

    private AppBridge() {
    }

    public static void init(Context context) {
        if (context != null) {
            appContext = context.getApplicationContext();
        }
    }

    public static void attach(MainActivity target) {
        activity = new WeakReference<>(target);
        target.syncFromBridge(snapshotLog(), running, stop);
    }

    public static void detach(MainActivity target) {
        MainActivity current = activity == null ? null : activity.get();
        if (current == target) {
            activity = null;
        }
    }

    public static void log(String text) {
        if (text == null || text.isEmpty()) {
            return;
        }
        synchronized (LOG) {
            LOG.append(text);
            if (LOG.length() > LOG_LIMIT) {
                LOG.delete(0, LOG.length() - (LOG_LIMIT - 20000));
            }
        }
        if (!flushPosted) {
            flushPosted = true;
            MAIN.postDelayed(AppBridge::flush, 220);
        }
    }

    private static void flush() {
        flushPosted = false;
        final String text = snapshotLog();
        MAIN.post(() -> {
            MainActivity target = activity == null ? null : activity.get();
            if (target != null) {
                target.appendLog(text);
            }
        });
    }

    public static String snapshotLog() {
        synchronized (LOG) {
            return LOG.toString();
        }
    }

    public static void clearLog() {
        synchronized (LOG) {
            LOG.setLength(0);
        }
    }

    public static void state(String text) {
        if (text == null) {
            return;
        }
        MAIN.post(() -> {
            MainActivity target = activity == null ? null : activity.get();
            if (target != null) {
                target.setStatus(text);
            }
        });
    }

    public static void record(String json) {
        if (json == null) {
            return;
        }
        MAIN.post(() -> {
            MainActivity target = activity == null ? null : activity.get();
            if (target != null) {
                target.showRecord(json);
            }
        });
    }

    public static void dashboard(String json) {
        if (json == null) {
            return;
        }
        MAIN.post(() -> {
            MainActivity target = activity == null ? null : activity.get();
            if (target != null) {
                target.updateDashboard(json);
            }
        });
    }

    public static void finished(String json) {
        running = false;
        MAIN.post(() -> {
            MainActivity target = activity == null ? null : activity.get();
            if (target != null) {
                target.finishRun(json);
            }
        });
    }

    public static boolean isRunning() {
        return running;
    }

    public static void setRunning(boolean value) {
        running = value;
    }

    public static boolean stopRequested() {
        return stop;
    }

    public static void requestStop() {
        stop = true;
        state("Stopping after the current attempt");
    }

    public static void clearStop() {
        stop = false;
    }

    public static String filesDir() {
        Context context = appContext;
        if (context == null) {
            return "";
        }
        try {
            return context.getFilesDir().getAbsolutePath();
        } catch (Throwable error) {
            return "";
        }
    }

    /** External shared storage when granted, otherwise app-private storage. */
    public static String storageRoot() {
        Context context = appContext;
        if (context == null) {
            return "";
        }
        boolean granted;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            granted = Environment.isExternalStorageManager();
        } else {
            granted = context.checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                    == PackageManager.PERMISSION_GRANTED;
        }
        File external = new File(Environment.getExternalStorageDirectory(), "AUTO_CREATE_CHAND");
        if (granted && writable(external)) {
            new File(external, "exports").mkdirs();
            return external.getAbsolutePath();
        }
        File fallback = new File(context.getFilesDir(), "AUTO_CREATE_CHAND");
        if (writable(fallback)) {
            new File(fallback, "exports").mkdirs();
            return fallback.getAbsolutePath();
        }
        return fallback.getAbsolutePath();
    }

    public static boolean externalStorageGranted() {
        Context context = appContext;
        if (context == null) {
            return false;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            return Environment.isExternalStorageManager();
        }
        return context.checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                == PackageManager.PERMISSION_GRANTED;
    }

    private static boolean writable(File directory) {
        try {
            if (!directory.isDirectory() && !directory.mkdirs()) {
                return false;
            }
            File probe = new File(directory, ".write_probe");
            FileOutputStream out = new FileOutputStream(probe);
            out.write(1);
            out.close();
            probe.delete();
            return true;
        } catch (Throwable error) {
            return false;
        }
    }

    public static String workbookPath() {
        String root = storageRoot();
        if (root.isEmpty()) {
            return "exports/accounts.xlsx";
        }
        return root + "/exports/accounts.xlsx";
    }

    public static String numbersPath() {
        String root = storageRoot();
        if (root.isEmpty()) {
            return "numbers.txt";
        }
        return root + "/numbers.txt";
    }

    public static String vexnumDir() {
        String root = storageRoot();
        if (root.isEmpty()) {
            return "em";
        }
        return root + "/em";
    }

    public static String facebookWorkbookPath() {
        return workbookPath();
    }

    public static String instagramWorkbookPath() {
        return workbookPath();
    }

    /** Convenience for the activity: is this record worth showing as a card? */
    public static JSONObject parse(String json) {
        try {
            return new JSONObject(json);
        } catch (Exception error) {
            return null;
        }
    }
}
