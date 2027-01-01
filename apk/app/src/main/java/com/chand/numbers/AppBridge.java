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
import java.nio.charset.StandardCharsets;

/** Small UI bus shared by the Python worker, the browser bridge and the activity. */
public final class AppBridge {

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final StringBuilder LOG = new StringBuilder();
    private static final Object LOG_LOCK = new Object();

    private static WeakReference<MainActivity> activity;
    private static Context appContext;
    private static volatile boolean running = false;
    private static volatile boolean stop = false;
    private static boolean flushPosted = false;
    private static File logFile;
    private static int fileOffset = 0;

    private AppBridge() {
    }

    public static void init(Context context) {
        if (context != null) {
            appContext = context.getApplicationContext();
        }
    }

    public static void attach(MainActivity target) {
        activity = new WeakReference<>(target);
        String full = snapshotLog();
        target.syncFromBridge(full, running, stop, full.length());
    }

    public static void detach(MainActivity target) {
        MainActivity current = activity == null ? null : activity.get();
        if (current == target) {
            activity = null;
        }
    }

    private static void scheduleFlush() {
        synchronized (LOG_LOCK) {
            if (flushPosted) {
                return;
            }
            flushPosted = true;
        }
        MAIN.postDelayed(AppBridge::flush, 180);
    }

    public static void log(String text) {
        if (text == null || text.isEmpty()) {
            return;
        }
        synchronized (LOG_LOCK) {
            LOG.append(text);
        }
        scheduleFlush();
    }

    private static void persistLocked(String snapshot) {
        Context context = appContext;
        if (context == null) {
            return;
        }
        if (snapshot.length() < fileOffset) {
            fileOffset = 0;
        }
        if (snapshot.length() == fileOffset) {
            return;
        }
        try {
            if (logFile == null) {
                File dir = new File(context.getFilesDir(), "logs");
                if (!dir.isDirectory()) {
                    dir.mkdirs();
                }
                logFile = new File(dir, "last_run.log");
            }
            FileOutputStream out = new FileOutputStream(logFile, fileOffset > 0);
            try {
                out.write(snapshot.substring(fileOffset).getBytes(StandardCharsets.UTF_8));
            } finally {
                out.close();
            }
            fileOffset = snapshot.length();
        } catch (Throwable ignored) {
        }
    }

    private static void flush() {
        String snapshot;
        synchronized (LOG_LOCK) {
            flushPosted = false;
            snapshot = LOG.toString();
            persistLocked(snapshot);
        }
        final String full = snapshot;
        final int length = snapshot.length();
        MAIN.post(() -> {
            MainActivity target = activity == null ? null : activity.get();
            if (target != null) {
                target.appendLog(full, length);
            }
        });
    }

    public static String snapshotLog() {
        synchronized (LOG_LOCK) {
            return LOG.toString();
        }
    }

    public static int logLength() {
        synchronized (LOG_LOCK) {
            return LOG.length();
        }
    }

    public static void clearLog() {
        synchronized (LOG_LOCK) {
            LOG.setLength(0);
            fileOffset = 0;
            if (logFile != null && logFile.exists()) {
                //noinspection ResultOfMethodCallIgnored
                logFile.delete();
            }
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
        flush();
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
