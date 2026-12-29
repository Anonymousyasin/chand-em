package com.chand.numbers;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputFilter;
import android.text.InputType;
import android.util.Log;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONArray;
import org.json.JSONObject;
import org.mozilla.geckoview.GeckoView;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.Locale;

public class MainActivity extends Activity {

    private static final int REQUEST_WRITE_STORAGE = 4101;
    private static final int REQUEST_NOTIFICATIONS = 4102;
    private static final int REQUEST_PICK_FILE = 4103;
    private static final String UI_PREFS = "chand_numbers_ui";

    private final Handler keepHandler = new Handler(Looper.getMainLooper());
    private long runStartedAt = 0L;
    private long lastNotifyAt = 0L;
    private int runTarget = 0;
    private String lastNotifyText = "";
    private boolean recordsBusy = false;

    private final Runnable keepTick = new Runnable() {
        @Override
        public void run() {
            if (AppBridge.isRunning()) {
                ChandBrowser.keepActive();
                keepHandler.postDelayed(this, 1000);
            }
        }
    };

    // run page
    private TextView statusLine;
    private TextView storageLine;
    private TextView logView;
    private ScrollView logScroll;
    private TextView dashboardView;
    private Button storageButton;
    private RadioGroup modeGroup;
    private RadioButton modeFile;
    private RadioButton modeVexnum;
    private View fileFields;
    private View vexnumFields;
    private EditText fileField;
    private EditText vexnumDirField;
    private EditText vexnumServiceField;
    private EditText countField;
    private EditText workersField;
    private EditText retriesField;
    private EditText delayField;
    private EditText passwordField;
    private Switch twofaSwitch;
    private Button startButton;
    private Button stopButton;
    private Button pickFileButton;
    private View detailCard;
    private TextView uidLine;
    private TextView urlLine;
    private TextView passLine;
    private TextView twofaLine;
    private TextView codeLine;
    private TextView cookieLine;
    private TextView xlsxLine;

    // tools page
    private EditText manualNumberField;
    private EditText manualFirstField;
    private EditText manualLastField;
    private EditText manualPasswordField;
    private Button manualButton;
    private EditText totpSecretField;
    private Button totpButton;
    private TextView totpResult;
    private TextView totpMeta;

    // records page
    private EditText recordsField;
    private Button recordsRefreshButton;
    private Button recordsCheckButton;
    private TextView recordsStats;
    private TextView recordsView;

    // pages / tabs / engine
    private View pageRun;
    private View pageTools;
    private View pageRecords;
    private Button tabRun;
    private Button tabTools;
    private Button tabRecords;
    private GeckoView engineView;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        AppBridge.init(getApplicationContext());
        bindViews();
        configureInputs();
        wireActions();
        loadUiPrefs();

        setStatus("Starting the embedded engine ...");
        AppBridge.attach(this);
        ChandBrowser.attach(this, engineView);
        updateStorageUi();
        showPage(0);
    }

    private void bindViews() {
        statusLine = findViewById(R.id.status_line);
        storageLine = findViewById(R.id.storage_line);
        logView = findViewById(R.id.log_view);
        logScroll = findViewById(R.id.log_scroll);
        dashboardView = findViewById(R.id.dashboard_view);
        storageButton = findViewById(R.id.btn_storage);
        modeGroup = findViewById(R.id.mode_group);
        modeFile = findViewById(R.id.mode_file);
        modeVexnum = findViewById(R.id.mode_vexnum);
        fileFields = findViewById(R.id.file_fields);
        vexnumFields = findViewById(R.id.vexnum_fields);
        fileField = findViewById(R.id.file_field);
        vexnumDirField = findViewById(R.id.vexnum_dir_field);
        vexnumServiceField = findViewById(R.id.vexnum_service_field);
        countField = findViewById(R.id.count_field);
        workersField = findViewById(R.id.workers_field);
        retriesField = findViewById(R.id.retries_field);
        delayField = findViewById(R.id.delay_field);
        passwordField = findViewById(R.id.password_field);
        twofaSwitch = findViewById(R.id.twofa_switch);
        startButton = findViewById(R.id.btn_run);
        stopButton = findViewById(R.id.btn_stop);
        pickFileButton = findViewById(R.id.btn_pick_file);
        detailCard = findViewById(R.id.detail_card);
        uidLine = findViewById(R.id.uid_line);
        urlLine = findViewById(R.id.url_line);
        passLine = findViewById(R.id.pass_line);
        twofaLine = findViewById(R.id.twofa_line);
        codeLine = findViewById(R.id.code_line);
        cookieLine = findViewById(R.id.cookie_line);
        xlsxLine = findViewById(R.id.xlsx_line);

        manualNumberField = findViewById(R.id.manual_number_field);
        manualFirstField = findViewById(R.id.manual_first_field);
        manualLastField = findViewById(R.id.manual_last_field);
        manualPasswordField = findViewById(R.id.manual_password_field);
        manualButton = findViewById(R.id.btn_manual_run);
        totpSecretField = findViewById(R.id.totp_secret_field);
        totpButton = findViewById(R.id.btn_totp);
        totpResult = findViewById(R.id.totp_result);
        totpMeta = findViewById(R.id.totp_meta);

        recordsField = findViewById(R.id.records_field);
        recordsRefreshButton = findViewById(R.id.btn_records_refresh);
        recordsCheckButton = findViewById(R.id.btn_records_check);
        recordsStats = findViewById(R.id.records_stats);
        recordsView = findViewById(R.id.records_view);

        pageRun = findViewById(R.id.page_run);
        pageTools = findViewById(R.id.page_tools);
        pageRecords = findViewById(R.id.page_records);
        tabRun = findViewById(R.id.tab_run);
        tabTools = findViewById(R.id.tab_tools);
        tabRecords = findViewById(R.id.tab_records);
        engineView = findViewById(R.id.engine_view);
    }

    private void configureInputs() {
        countField.setFilters(new InputFilter[]{new InputFilter.LengthFilter(5)});
        countField.setInputType(InputType.TYPE_CLASS_NUMBER);
        workersField.setFilters(new InputFilter[]{new InputFilter.LengthFilter(1)});
        workersField.setInputType(InputType.TYPE_CLASS_NUMBER);
        retriesField.setFilters(new InputFilter[]{new InputFilter.LengthFilter(1)});
        retriesField.setInputType(InputType.TYPE_CLASS_NUMBER);
        delayField.setFilters(new InputFilter[]{new InputFilter.LengthFilter(4)});
        delayField.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);
    }

    private void wireActions() {
        startButton.setOnClickListener(v -> beginRun());
        stopButton.setOnClickListener(v -> {
            AppBridge.requestStop();
            stopButton.setEnabled(false);
            stopButton.setText("Stopping");
        });
        storageButton.setOnClickListener(v -> requestStorageAccess());
        pickFileButton.setOnClickListener(v -> pickNumbersFile());
        manualButton.setOnClickListener(v -> beginManual());
        totpButton.setOnClickListener(v -> generateTotp());
        recordsRefreshButton.setOnClickListener(v -> refreshRecords());
        recordsCheckButton.setOnClickListener(v -> checkAccounts());
        tabRun.setOnClickListener(v -> showPage(0));
        tabTools.setOnClickListener(v -> showPage(1));
        tabRecords.setOnClickListener(v -> showPage(2));
        modeGroup.setOnCheckedChangeListener((group, checkedId) -> updateSourceFields());
        findViewById(R.id.btn_folder).setOnClickListener(v ->
                copyToClipboard("chand folder", AppBridge.storageRoot()));
        findViewById(R.id.btn_workbook).setOnClickListener(v ->
                copyToClipboard("workbook path", AppBridge.workbookPath()));
        findViewById(R.id.btn_github).setOnClickListener(v ->
                openUrl("https://github.com/Anonymousyasin/chand-em"));
    }

    private void loadUiPrefs() {
        SharedPreferences prefs = getSharedPreferences(UI_PREFS, MODE_PRIVATE);
        fileField.setText(prefs.getString("file", AppBridge.numbersPath()));
        vexnumDirField.setText(prefs.getString("em_dir", AppBridge.vexnumDir()));
        vexnumServiceField.setText(prefs.getString("service", "FACEBOOK 1"));
        countField.setText(prefs.getString("limit", "1"));
        workersField.setText(prefs.getString("workers", "1"));
        retriesField.setText(prefs.getString("retries", "1"));
        delayField.setText(prefs.getString("delay", "0"));
        twofaSwitch.setChecked(prefs.getBoolean("twofa", false));
        recordsField.setText(prefs.getString("records", AppBridge.workbookPath()));
        String mode = prefs.getString("mode", "file");
        if ("vexnum".equals(mode)) {
            modeVexnum.setChecked(true);
        } else {
            modeFile.setChecked(true);
        }
        updateSourceFields();
    }

    private void saveUiPrefs() {
        SharedPreferences.Editor editor = getSharedPreferences(UI_PREFS, MODE_PRIVATE).edit();
        editor.putString("mode", modeVexnum.isChecked() ? "vexnum" : "file");
        editor.putString("file", fileField.getText().toString().trim());
        editor.putString("em_dir", vexnumDirField.getText().toString().trim());
        editor.putString("service", vexnumServiceField.getText().toString().trim());
        editor.putString("limit", countField.getText().toString().trim());
        editor.putString("workers", workersField.getText().toString().trim());
        editor.putString("retries", retriesField.getText().toString().trim());
        editor.putString("delay", delayField.getText().toString().trim());
        editor.putBoolean("twofa", twofaSwitch.isChecked());
        editor.putString("records", recordsField.getText().toString().trim());
        editor.apply();
    }

    private void updateSourceFields() {
        boolean vexnum = modeVexnum.isChecked();
        fileFields.setVisibility(vexnum ? View.GONE : View.VISIBLE);
        vexnumFields.setVisibility(vexnum ? View.VISIBLE : View.GONE);
        if (vexnum) {
            if (countField.getText().toString().trim().isEmpty()
                    || "0".equals(countField.getText().toString().trim())) {
                countField.setText("1");
            }
        }
    }

    private void showPage(int page) {
        pageRun.setVisibility(page == 0 ? View.VISIBLE : View.GONE);
        pageTools.setVisibility(page == 1 ? View.VISIBLE : View.GONE);
        pageRecords.setVisibility(page == 2 ? View.VISIBLE : View.GONE);
        styleTab(tabRun, page == 0);
        styleTab(tabTools, page == 1);
        styleTab(tabRecords, page == 2);
        if (page == 2) {
            refreshRecords();
        }
    }

    private void styleTab(Button tab, boolean selected) {
        tab.setBackgroundTintList(android.content.res.ColorStateList.valueOf(
                getColor(selected ? R.color.ember : R.color.panel)));
        tab.setTextColor(getColor(selected ? R.color.ink : R.color.muted));
    }

    @Override
    protected void onResume() {
        super.onResume();
        keepHandler.removeCallbacks(keepTick);
        AppBridge.init(getApplicationContext());
        AppBridge.attach(this);
        updateStorageUi();
    }

    @Override
    protected void onPause() {
        super.onPause();
        keepHandler.removeCallbacks(keepTick);
        if (AppBridge.isRunning()) {
            keepHandler.postDelayed(keepTick, 500);
        }
    }

    @Override
    protected void onDestroy() {
        saveUiPrefs();
        AppBridge.detach(this);
        super.onDestroy();
    }

    // ------------------------------------------------------------------ storage
    private void updateStorageUi() {
        String currentRoot = AppBridge.storageRoot();
        String privateRoot = new File(getFilesDir(), "AUTO_CREATE_CHAND").getAbsolutePath();
        if (!currentRoot.equals(privateRoot)) {
            migrateDefaultPath(fileField, privateRoot + "/numbers.txt",
                    currentRoot + "/numbers.txt");
            migrateDefaultPath(vexnumDirField, privateRoot + "/em",
                    currentRoot + "/em");
            migrateDefaultPath(recordsField, privateRoot + "/exports/accounts.xlsx",
                    currentRoot + "/exports/accounts.xlsx");
        }
        if (recordsField != null && recordsField.getText().toString().trim().isEmpty()) {
            recordsField.setText(AppBridge.workbookPath());
        }
        boolean external = AppBridge.externalStorageGranted();
        if (external) {
            storageLine.setText(getString(R.string.storage_external)
                    + "\n" + currentRoot
                    + "\n" + AppBridge.workbookPath());
            storageButton.setVisibility(View.GONE);
        } else {
            storageLine.setText(getString(R.string.storage_private)
                    + "\n\n" + AppBridge.workbookPath());
            storageButton.setVisibility(View.VISIBLE);
        }
    }

    private void migrateDefaultPath(EditText field, String oldDefault, String newDefault) {
        if (field == null) {
            return;
        }
        String value = field.getText().toString().trim();
        if (value.isEmpty() || value.equals(oldDefault)) {
            field.setText(newDefault);
        }
    }

    private void requestStorageAccess() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            try {
                Intent intent = new Intent(
                        Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        Uri.parse("package:" + getPackageName()));
                startActivity(intent);
                return;
            } catch (Exception ignored) {
            }
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
                return;
            } catch (Exception ignored) {
            }
            toast("Open Settings > Apps > chand numbers > Permissions");
            return;
        }
        requestPermissions(new String[]{android.Manifest.permission.WRITE_EXTERNAL_STORAGE},
                REQUEST_WRITE_STORAGE);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQUEST_WRITE_STORAGE) {
            return;
        }
        boolean granted = grantResults.length > 0
                && grantResults[0] == PackageManager.PERMISSION_GRANTED;
        updateStorageUi();
        toast(granted ? "Storage granted" : "Storage not granted; using app-private folder");
    }

    private void pickNumbersFile() {
        try {
            Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType("*/*");
            startActivityForResult(intent, REQUEST_PICK_FILE);
        } catch (Exception error) {
            toast("No file picker available; type the path instead");
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQUEST_PICK_FILE || resultCode != RESULT_OK
                || data == null || data.getData() == null) {
            return;
        }
        final Uri uri = data.getData();
        new Thread(() -> {
            String message;
            String savedPath = "";
            try {
                String name = uri.getLastPathSegment();
                if (name == null || name.trim().isEmpty()) {
                    name = "numbers.txt";
                }
                int slash = name.lastIndexOf('/');
                if (slash >= 0) {
                    name = name.substring(slash + 1);
                }
                name = name.replaceAll("[^A-Za-z0-9._-]", "_");
                if (!name.contains(".")) {
                    name = name + ".txt";
                }
                File target = new File(AppBridge.storageRoot(), name);
                InputStream input = getContentResolver().openInputStream(uri);
                if (input == null) {
                    throw new IllegalStateException("could not open selected file");
                }
                FileOutputStream out = new FileOutputStream(target);
                byte[] buffer = new byte[8192];
                int read;
                while ((read = input.read(buffer)) > 0) {
                    out.write(buffer, 0, read);
                }
                out.close();
                input.close();
                savedPath = target.getAbsolutePath();
                message = "Copied to " + savedPath;
            } catch (Throwable error) {
                message = "Could not copy file: " + error;
            }
            final String path = savedPath;
            final String output = message;
            runOnUiThread(() -> {
                if (!path.isEmpty()) {
                    fileField.setText(path);
                    modeFile.setChecked(true);
                    updateSourceFields();
                    saveUiPrefs();
                }
                toast(output);
            });
        }, "chand-pick-file").start();
    }

    // ------------------------------------------------------------------ run helpers
    private int readInt(EditText field, int fallback, int low, int high) {
        String raw = field.getText().toString().trim();
        int value;
        try {
            value = Integer.parseInt(raw);
        } catch (NumberFormatException error) {
            value = fallback;
        }
        if (value < low) {
            value = low;
        }
        if (value > high) {
            value = high;
        }
        field.setText(String.valueOf(value));
        return value;
    }

    private double readDouble(EditText field, double fallback, double low, double high) {
        String raw = field.getText().toString().trim();
        double value;
        try {
            value = Double.parseDouble(raw);
        } catch (NumberFormatException error) {
            value = fallback;
        }
        if (Double.isNaN(value) || value < low) {
            value = low;
        }
        if (value > high) {
            value = high;
        }
        field.setText(value == Math.floor(value) ? String.valueOf((int) value) : String.valueOf(value));
        return value;
    }

    private void requestBatteryExemption() {
        android.os.PowerManager power =
                (android.os.PowerManager) getSystemService(POWER_SERVICE);
        if (power == null || power.isIgnoringBatteryOptimizations(getPackageName())) {
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Keep running in background")
                .setMessage("Allow chand numbers to run without battery restrictions? This keeps account creation alive with the screen off.")
                .setPositiveButton("Allow", (dialog, which) -> {
                    try {
                        startActivity(new Intent(
                                Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                                Uri.parse("package:" + getPackageName())));
                    } catch (Exception error) {
                        startActivity(new Intent(
                                Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
                    }
                })
                .setNegativeButton("Later", null)
                .show();
    }

    private void beginRun() {
        if (AppBridge.isRunning()) {
            toast("A run is already active");
            return;
        }
        if (!AppBridge.externalStorageGranted()) {
            toast("Grant All files access first");
            requestStorageAccess();
            return;
        }

        boolean vexnum = modeVexnum.isChecked();
        final int limit = readInt(countField, vexnum ? 1 : 0, 0, 10000);
        if (vexnum && limit <= 0) {
            countField.setText("1");
            toast("Set a Vexnum count above 0");
            return;
        }
        final int workers = readInt(workersField, 1, 0, 6);
        final int retries = readInt(retriesField, 1, 1, 6);
        final double delay = readDouble(delayField, 0, 0, 600);
        String password = passwordField.getText().toString().trim();
        String xlsxPath = recordsField.getText().toString().trim();
        if (xlsxPath.isEmpty()) {
            xlsxPath = AppBridge.workbookPath();
        }
        String numbersPath = fileField.getText().toString().trim();
        String emDir = vexnumDirField.getText().toString().trim();
        String service = vexnumServiceField.getText().toString().trim();

        if (vexnum) {
            if (emDir.isEmpty()) {
                toast("Set the Vexnum folder");
                return;
            }
            if (!new File(emDir, "config.json").isFile()) {
                toast("config.json not found in " + emDir);
                return;
            }
            if (service.isEmpty()) {
                service = "FACEBOOK 1";
                vexnumServiceField.setText(service);
            }
        } else {
            if (numbersPath.isEmpty()) {
                toast("Set a numbers file");
                return;
            }
            if (!new File(numbersPath).isFile()) {
                toast("Numbers file not found: " + numbersPath);
                return;
            }
        }
        saveUiPrefs();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
                && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(
                    new String[]{android.Manifest.permission.POST_NOTIFICATIONS},
                    REQUEST_NOTIFICATIONS);
        }
        requestBatteryExemption();

        String cfgJson;
        try {
            JSONObject cfg = new JSONObject();
            cfg.put("numbers", numbersPath);
            cfg.put("xlsx_path", xlsxPath);
            cfg.put("limit", limit);
            cfg.put("password", password);
            cfg.put("workers", workers);
            cfg.put("retries", retries);
            cfg.put("delay", delay);
            cfg.put("twofa", twofaSwitch.isChecked());
            cfg.put("vexnum", vexnum);
            cfg.put("em_dir", emDir);
            cfg.put("service", service);
            cfgJson = cfg.toString();
        } catch (Throwable error) {
            toast("Could not build run config: " + error);
            return;
        }
        runTarget = vexnum ? limit : (limit > 0 ? limit : 0);
        String startStatus = vexnum
                ? "Starting Vexnum feed · " + limit + " account(s) on " + (workers == 0 ? "auto" : workers) + " lane(s)"
                : "Starting signup from " + new File(numbersPath).getName();
        startPythonTask("start_run", cfgJson, startStatus, true);
    }

    private void beginManual() {
        if (AppBridge.isRunning()) {
            toast("Wait for the active run to finish");
            return;
        }
        if (!AppBridge.externalStorageGranted()) {
            toast("Grant All files access first");
            requestStorageAccess();
            return;
        }
        String number = manualNumberField.getText().toString().trim();
        String digits = number.replaceAll("[^0-9]", "");
        if (digits.length() < 7) {
            toast("Enter a valid phone number");
            return;
        }
        String xlsxPath = recordsField.getText().toString().trim();
        if (xlsxPath.isEmpty()) {
            xlsxPath = AppBridge.workbookPath();
        }
        saveUiPrefs();
        String cfgJson;
        try {
            JSONObject cfg = new JSONObject();
            cfg.put("number", "+" + digits);
            cfg.put("first", manualFirstField.getText().toString().trim());
            cfg.put("last", manualLastField.getText().toString().trim());
            cfg.put("password", manualPasswordField.getText().toString().trim());
            cfg.put("xlsx_path", xlsxPath);
            cfg.put("twofa", twofaSwitch.isChecked());
            cfg.put("workers", 1);
            cfg.put("retries", 1);
            cfg.put("delay", 0);
            cfg.put("numbers", fileField.getText().toString().trim());
            cfgJson = cfg.toString();
        } catch (Throwable error) {
            toast("Could not build manual config: " + error);
            return;
        }
        runTarget = 1;
        showPage(0);
        startPythonTask("run_manual", cfgJson, "Creating account for +" + digits, false);
    }

    private void startPythonTask(String function, String cfgJson, String startStatus, boolean multi) {
        AppBridge.clearStop();
        AppBridge.setRunning(true);
        AppBridge.clearLog();
        runStartedAt = System.currentTimeMillis();
        lastNotifyAt = 0L;
        lastNotifyText = "";
        logView.setText("");
        dashboardView.setText(multi ? "Starting run ..." : "Creating manual account ...");
        detailCard.setVisibility(View.GONE);
        startButton.setEnabled(false);
        manualButton.setEnabled(false);
        stopButton.setEnabled(true);
        stopButton.setText(getString(R.string.stop));
        setStatus(startStatus);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        RunService.start(getApplicationContext());
        new Thread(() -> {
            try {
                ensurePython(getApplicationContext());
                Python.getInstance()
                        .getModule("chand_android")
                        .callAttr(function, cfgJson);
            } catch (Throwable error) {
                String trace = Log.getStackTraceString(error);
                AppBridge.log("\n[!] java: " + trace + "\n");
                String message = String.valueOf(error);
                AppBridge.finished("{\"error\":" + JSONObject.quote(message) + "}");
            }
        }, "chand-python").start();
    }

    private static synchronized void ensurePython(Context context) {
        if (!Python.isStarted()) {
            Python.start(new AndroidPlatform(context.getApplicationContext()));
        }
    }

    // ------------------------------------------------------------------ bridge callbacks
    public void syncFromBridge(String log, boolean running, boolean stopping) {
        logView.setText(log == null ? "" : log);
        scrollLogToBottom();
        startButton.setEnabled(!running);
        manualButton.setEnabled(!running);
        stopButton.setEnabled(running && !stopping);
        stopButton.setText(stopping ? "Stopping" : getString(R.string.stop));
    }

    public void appendLog(String text) {
        if (text == null) {
            return;
        }
        logView.setText(text);
        scrollLogToBottom();
    }

    private void scrollLogToBottom() {
        logScroll.post(() -> logScroll.fullScroll(View.FOCUS_DOWN));
    }

    public void setStatus(String text) {
        statusLine.setText(text == null ? "" : text);
    }

    public void updateDashboard(String json) {
        JSONObject data = AppBridge.parse(json);
        if (data == null) {
            return;
        }
        int made = data.optInt("made", 0);
        int failed = data.optInt("failed", 0);
        int attempts = data.optInt("attempts", 0);
        int finished = data.optInt("finished", 0);
        int total = data.optInt("total", 0);
        double elapsed = data.optDouble("elapsed", 0);
        String mode = data.optString("mode", "");
        String source = data.optString("source", "");
        String engine = data.optString("engine", "");
        JSONArray lanes = data.optJSONArray("lanes");
        int active = 0;
        StringBuilder body = new StringBuilder();
        double rate = elapsed > 0.5 ? made / elapsed * 60.0 : 0.0;
        body.append(String.format(Locale.US,
                "made %d/%s  failed %d  attempts %d\nrate %.1f/min  elapsed %s  %s",
                made, total > 0 ? String.valueOf(total) : "?",
                failed, attempts, rate, mmss(elapsed), engine));
        if (!mode.isEmpty()) {
            body.append("\n").append(mode);
            if (!source.isEmpty()) {
                body.append(" · ").append(source);
            }
        }
        body.append("\n\nLANES\n");
        if (lanes == null || lanes.length() == 0) {
            body.append("waiting for workers ...");
        } else {
            for (int i = 0; i < lanes.length(); i++) {
                JSONObject lane = lanes.optJSONObject(i);
                if (lane == null) {
                    continue;
                }
                boolean laneActive = lane.optBoolean("active", false);
                if (laneActive) {
                    active++;
                }
                int wid = lane.optInt("wid", i + 1);
                String number = lane.optString("number", "");
                String stage = lane.optString("stage", "idle");
                String detail = lane.optString("detail", "");
                String identity = lane.optString("identity", "");
                int secs = (int) Math.max(0, lane.optDouble("elapsed", 0));
                StringBuilder line = new StringBuilder();
                line.append("w").append(wid).append("  ");
                if (number.isEmpty()) {
                    line.append("idle");
                } else {
                    line.append(number).append("  ").append(stage);
                    if (!detail.isEmpty()) {
                        line.append(" · ").append(detail);
                    }
                    if (!identity.isEmpty()) {
                        line.append(" · ").append(identity);
                    }
                    line.append(" · ").append(secs).append("s");
                    if (!laneActive) {
                        line.append("  (done)");
                    }
                }
                body.append(line).append("\n");
            }
        }
        dashboardView.setText(body.toString().trim());

        int runTotal = total > 0 ? total : runTarget;
        String line = made + "/" + (runTotal > 0 ? runTotal : "?")
                + " · " + active + " active"
                + " · failed " + failed
                + " · " + String.format(Locale.US, "%.1f/min", rate)
                + " · " + finished + " finished";
        setStatus(line);
        long now = System.currentTimeMillis();
        if (!line.equals(lastNotifyText) && now - lastNotifyAt > 2000) {
            lastNotifyAt = now;
            lastNotifyText = line;
            RunService.update(getApplicationContext(), line);
        }
    }

    private static String mmss(double seconds) {
        int total = (int) Math.max(0, seconds);
        return String.format(Locale.US, "%02d:%02d", total / 60, total % 60);
    }

    public void showRecord(String json) {
        JSONObject record = AppBridge.parse(json);
        if (record == null) {
            return;
        }
        String status = record.optString("status", "").trim();
        if ("failed".equalsIgnoreCase(status)) {
            return;
        }
        String uid = record.optString("uid", "").trim();
        String password = record.optString("fb pass",
                record.optString("ig pass", record.optString("pass", "")));
        String fallbackUrl = uid.isEmpty() ? "" : "https://www.facebook.com/profile.php?id=" + uid;
        String url = record.optString("url", fallbackUrl);
        String twofa = record.optString("2fa key", record.optString("2fa", ""));
        if (twofa.trim().isEmpty()) {
            twofa = "not enrolled";
        }
        String code = record.optString("2fa code", "");
        String cookies = record.optString("cookie", record.optString("cookies", ""));
        uidLine.setText(uid.isEmpty() ? "not issued yet" : uid);
        urlLine.setText(url.isEmpty() ? "saved at OTP verification" : url);
        passLine.setText(password);
        twofaLine.setText(twofa);
        codeLine.setText(code.isEmpty() ? "-" : code);
        cookieLine.setText(cookies.isEmpty() ? "-" : cookies);
        xlsxLine.setText(record.optString("xlsx", AppBridge.workbookPath()));
        detailCard.setVisibility(View.VISIBLE);
    }

    public void finishRun(String json) {
        startButton.setEnabled(true);
        manualButton.setEnabled(true);
        stopButton.setEnabled(false);
        stopButton.setText(getString(R.string.stop));
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        RunService.stop(getApplicationContext());
        JSONObject result = AppBridge.parse(json);
        if (result == null) {
            setStatus("Run finished");
            dashboardView.setText("Run finished");
            return;
        }
        if (result.has("error")) {
            String message = "Run failed: " + result.optString("error", "unknown error");
            setStatus(message);
            dashboardView.setText(message);
            return;
        }
        int made = result.optInt("made", 0);
        int failed = result.optInt("failed", 0);
        int target = result.optInt("target", runTarget > 0 ? runTarget : made);
        int seconds = result.optInt("seconds", 0);
        int attempts = result.optInt("attempts", 0);
        String summary = "Done: " + made + "/" + target
                + " made · " + failed + " failed"
                + " · " + attempts + " attempt" + (attempts == 1 ? "" : "s")
                + " · " + seconds + "s";
        setStatus(summary);
        dashboardView.setText(summary + "\n" + result.optString("xlsx",
                AppBridge.workbookPath()));
    }

    // ------------------------------------------------------------------ tools
    private void generateTotp() {
        final String secret = totpSecretField.getText().toString().trim();
        if (secret.isEmpty()) {
            totpResult.setText(getString(R.string.totp_idle));
            totpMeta.setText("");
            return;
        }
        totpButton.setEnabled(false);
        new Thread(() -> {
            String raw;
            try {
                ensurePython(getApplicationContext());
                raw = String.valueOf(Python.getInstance()
                        .getModule("chand_android")
                        .callAttr("totp", secret));
            } catch (Throwable error) {
                raw = "{\"ok\":false,\"error\":" + JSONObject.quote(String.valueOf(error)) + "}";
            }
            final String output = raw;
            runOnUiThread(() -> {
                totpButton.setEnabled(true);
                JSONObject data = AppBridge.parse(output);
                if (data == null) {
                    totpResult.setText("Could not generate code");
                    totpMeta.setText(output);
                    return;
                }
                if (!data.optBoolean("ok", false)) {
                    totpResult.setText("Invalid secret");
                    totpMeta.setText(data.optString("error", ""));
                    return;
                }
                String code = data.optString("code", "");
                if (code.length() == 6) {
                    code = code.substring(0, 3) + " " + code.substring(3);
                }
                totpResult.setText(code);
                totpMeta.setText("valid " + data.optInt("remaining", 0)
                        + "s · " + data.optInt("period", 30) + "s period");
            });
        }, "chand-totp").start();
    }

    // ------------------------------------------------------------------ records page
    private void refreshRecords() {
        if (recordsBusy) {
            return;
        }
        recordsBusy = true;
        final String path = recordsField.getText().toString().trim().isEmpty()
                ? AppBridge.workbookPath() : recordsField.getText().toString().trim();
        recordsStats.setText("reading ...");
        new Thread(() -> {
            String stats;
            String view;
            try {
                ensurePython(getApplicationContext());
                Python py = Python.getInstance();
                stats = String.valueOf(py.getModule("chand_android")
                        .callAttr("workbook_stats", path));
                view = String.valueOf(py.getModule("chand_android")
                        .callAttr("records_view", path));
            } catch (Throwable error) {
                stats = "records failed: " + error;
                view = stats;
            }
            final String outStats = stats;
            final String outView = view;
            runOnUiThread(() -> {
                recordsBusy = false;
                recordsStats.setText(outStats);
                recordsView.setText(outView);
            });
        }, "chand-records").start();
    }

    private void checkAccounts() {
        if (AppBridge.isRunning()) {
            toast("Wait for the account run to finish");
            return;
        }
        if (recordsBusy) {
            return;
        }
        recordsBusy = true;
        final String path = recordsField.getText().toString().trim().isEmpty()
                ? AppBridge.workbookPath() : recordsField.getText().toString().trim();
        recordsCheckButton.setEnabled(false);
        recordsCheckButton.setText("Checking ...");
        recordsView.setText("Checking accounts in " + path + " ...");
        recordsStats.setText("checking ...");
        new Thread(() -> {
            String result;
            String stats;
            try {
                ensurePython(getApplicationContext());
                Python py = Python.getInstance();
                result = String.valueOf(py.getModule("chand_android")
                        .callAttr("check_uids", path));
                stats = String.valueOf(py.getModule("chand_android")
                        .callAttr("workbook_stats", path));
            } catch (Throwable error) {
                result = "check failed: " + error;
                stats = result;
            }
            final String outResult = result;
            final String outStats = stats;
            runOnUiThread(() -> {
                recordsBusy = false;
                recordsCheckButton.setEnabled(true);
                recordsCheckButton.setText(getString(R.string.records_check));
                recordsView.setText(outResult);
                recordsStats.setText(outStats);
            });
        }, "chand-uid-check").start();
    }

    // ------------------------------------------------------------------ misc
    @Override
    public void onBackPressed() {
        if (!AppBridge.isRunning()) {
            super.onBackPressed();
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Run in progress")
                .setMessage("Accounts are being created. The run can keep going in the background.")
                .setPositiveButton("Run in background", (dialog, which) -> moveTaskToBack(true))
                .setNeutralButton("Stop and exit", (dialog, which) -> {
                    AppBridge.requestStop();
                    finish();
                })
                .setNegativeButton("Keep running", null)
                .show();
    }

    private void copyToClipboard(String label, String text) {
        try {
            ClipboardManager clipboard = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText(label, text));
                toast("Copied: " + text);
            }
        } catch (Exception error) {
            toast("Could not copy");
        }
    }

    private void openUrl(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception error) {
            toast("No browser available");
        }
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }
}
