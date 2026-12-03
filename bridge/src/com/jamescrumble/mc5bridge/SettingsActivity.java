package com.jamescrumble.mc5bridge;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.graphics.Color;
import android.os.Bundle;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.util.TypedValue;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;

/**
 * Launcher screen of the bridge (layout and widgets after the EW3 bridge's SettingsActivity): the bridge's language, the state of the game, the server
 * mode, debugging, and "Играть" / "Play", which starts the backend (embedded server or forwarders) and then the game.
 */
public final class SettingsActivity extends Activity {
    private static final int BG = Color.rgb(18, 22, 26), FG = Color.rgb(230, 235, 238), DIM = Color.rgb(140, 150, 156),
            ACCENT = Color.rgb(128, 203, 196), WARN = Color.rgb(255, 183, 77);

    private Settings settings;
    private float dp;
    private TextView gameInfo, serverInfo, notifyInfo, folderInfo;
    private EditText serverAddr;
    private boolean hadAccess, asked;
    private AlertDialog busy;
    /** Unsaved settings carried over the recreate() of a language switch. */
    private static Settings keep;

    @Override protected void onCreate(Bundle state) {
        // the theme is set here, not in the manifest: in the combined APK the manifest is the game's (no bridge resources)
        setTheme(android.R.style.Theme_Material_NoActionBar);
        super.onCreate(state);
        getWindow().setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(0xFF000000));
        getWindow().setStatusBarColor(0xFF12161A);
        getWindow().setNavigationBarColor(0xFF12161A);
        dp = getResources().getDisplayMetrics().density;
        settings = Settings.load(this);   // also applies the saved language
        if (keep != null) { settings = keep; keep = null; }
        GameWatch.install(this);
        BridgeLog.hookCrashes(this);

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(px(20), px(16), px(20), px(24));
        col.addView(text(Lang.t("Modern Combat 5 — мост", "Modern Combat 5 — bridge"), 22, FG, true));
        col.addView(text(Lang.t("Сервер и запуск игры на этом телефоне. Настрой и нажми «Играть».",
                "Server and game launcher on this phone. Set it up and tap “Play”."), 13, DIM, false));
        folderInfo = text("", 12, DIM, false);
        folderInfo.setPadding(0, px(6), 0, 0);
        col.addView(folderInfo);

        col.addView(section("Язык · Language"));   // in both languages: found whichever is on
        col.addView(languages());

        col.addView(section(Lang.t("Игра", "Game")));
        gameInfo = text("", 14, FG, false);
        gameInfo.setPadding(0, px(6), 0, 0);
        col.addView(gameInfo);

        col.addView(section(Lang.t("Сервер", "Server")));
        notifyInfo = text(Lang.t("Уведомления выключены: Android может остановить сервер, когда игра свёрнута. Нажмите здесь, чтобы разрешить уведомления.",
                "Notifications are off: Android may stop the server while the game is in the background. Tap here to allow notifications."), 13, WARN, false);
        notifyInfo.setPadding(0, px(8), 0, px(2));
        notifyInfo.setOnClickListener(v -> startActivity(new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, getPackageName())));
        col.addView(notifyInfo);
        col.addView(toggle(Lang.t("Подключаться к другому серверу", "Connect to another server"), Settings.SERVER_CUSTOM, Lang.t(
                "Выкл: игра работает со встроенным сервером (он запускается этим приложением). Вкл: игра подключается к серверу по адресу ниже "
                        + "(например, второй телефон с этим мостом или компьютер с server/mc5server.py), встроенный сервер не запускается. "
                        + "Нужен IPv4-адрес; порты те же, что у встроенного: 18080, 18443, 33508, 33600–33602.",
                "Off: the game uses the built-in server (this app starts it). On: the game connects to the server at the address below "
                        + "(for example a second phone with this bridge, or a computer running server/mc5server.py); the built-in server does not start. "
                        + "Needs an IPv4 address; the ports are the built-in server's: 18080, 18443, 33508, 33600–33602.")));
        serverAddr = new EditText(this);
        serverAddr.setHint("192.168.1.20");
        serverAddr.setText(settings.get(Settings.SERVER_ADDR));
        serverAddr.setTextColor(FG);
        serverAddr.setHintTextColor(DIM);
        serverAddr.setSingleLine();
        // TYPE_NUMBER_FLAG_DECIMAL would allow a single dot; an IPv4 address has three
        serverAddr.setKeyListener(android.text.method.DigitsKeyListener.getInstance("0123456789."));
        serverAddr.setRawInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);   // the keyboard shows the dot
        // the full-screen input of the landscape keyboard applies the type's own filter (one dot at most) to what is typed: keep it off
        serverAddr.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_EXTRACT_UI | android.view.inputmethod.EditorInfo.IME_ACTION_DONE);
        serverAddr.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence c, int a, int b, int d) { }
            @Override public void onTextChanged(CharSequence c, int a, int b, int d) { }
            @Override public void afterTextChanged(Editable e) {
                settings.v.put(Settings.SERVER_ADDR, e.toString().trim());
                showServer();
            }
        });
        col.addView(serverAddr, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        col.addView(toggle(Lang.t("Доступ из локальной сети", "Access from the local network"), Settings.SERVER_LAN, Lang.t(
                "Выкл: встроенный сервер слушает только этот телефон (127.0.0.1). Вкл: сервер виден в домашней сети, и другой телефон с этим мостом "
                        + "может подключиться к нему («Подключаться к другому серверу» на втором телефоне). Работа в фоне держится уведомлением; "
                        + "в этом режиме телефон не засыпает, пока сервер запущен. Применяется после перезапуска моста (приложение перезапустит себя).",
                "Off: the built-in server listens to this phone only (127.0.0.1). On: the server is visible on the home network, and another phone with "
                        + "this bridge can connect to it (“Connect to another server” on the second phone). A notification keeps it running in the background; "
                        + "in this mode the phone does not sleep while the server runs. Takes effect after the bridge restarts (the app restarts itself).")));
        serverInfo = text("", 13, FG, false);
        serverInfo.setTextIsSelectable(true);
        serverInfo.setPadding(0, px(6), 0, 0);
        col.addView(serverInfo);
        applyCustomState();

        col.addView(section(Lang.t("Отладка", "Debugging")));
        col.addView(toggle(Lang.t("Подробный журнал сервера", "Verbose server log"), Settings.SERVER_DEBUG, Lang.t(
                "Включает подробный журнал HTTP-сервера (uvicorn debug). Нужен только для поиска ошибок; применяется после перезапуска моста.",
                "Turns on the verbose log of the HTTP server (uvicorn debug). Only needed to track down errors; takes effect after the bridge restarts.")));
        Button log = button(Lang.t("Показать журнал сервера", "Show server log"));
        log.setOnClickListener(v -> showLog());
        col.addView(log);

        ScrollView sv = new ScrollView(this);
        sv.addView(col, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        Button reset = button(Lang.t("Вернуть как было", "Reset"));
        reset.setOnClickListener(v -> {
            settings.v.clear();
            settings.save(this);
            recreate();
        });
        Button saveOnly = button(Lang.t("Сохранить", "Save"));
        saveOnly.setOnClickListener(v -> { if (save()) Toast.makeText(this, Lang.t("Сохранено", "Saved"), Toast.LENGTH_SHORT).show(); });
        Button play = button(Lang.t("Играть", "Play"));
        play.setOnClickListener(v -> { if (save()) play(); });
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setPadding(px(16), px(4), px(16), px(8));
        for (Button bt : new Button[] {reset, saveOnly, play}) {
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            lp.setMargins(px(4), 0, px(4), 0);
            bar.addView(bt, lp);
        }
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);
        root.addView(sv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        root.addView(bar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        setContentView(root);
        hadAccess = Storage.hasAccess(this);
        refresh();
        ServerService.askNotifications(this);
        if (!hadAccess) askAccess();
    }

    @Override protected void onResume() {
        super.onResume();
        hadAccess = Storage.hasAccess(this);
        refresh();
    }

    @Override public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        if (code == 2) Storage.afterRequest(this);   // 2: storage (Storage.requestAccess); 3: notifications
        refresh();
    }

    private void refresh() {
        if (gameInfo == null) return;
        File shared = Storage.shared(this);
        folderInfo.setText(Lang.t("Папка для файлов игры: ", "Folder for the game files: ") + shared.getPath() + (Storage.hasAccess(this) ? ""
                : Lang.t("\n(нет доступа " + Storage.accessTo() + ": нажмите «Играть» или откройте настройки приложения и разрешите)",
                        "\n(no access " + Storage.accessTo() + ": tap “Play” or open the app settings and allow it)")));
        gameInfo.setText(gameState());
        showServer();
    }

    /** Is the game installed, and which one. */
    private String gameState() {
        if (Storage.combined(this)) return Lang.t("Игра встроена в это приложение.", "The game is built into this app.");
        try {
            PackageInfo pi = getPackageManager().getPackageInfo(Storage.GAME_PACKAGE, 0);
            return Lang.t("Игра установлена: версия " + pi.versionName + " (код " + pi.getLongVersionCode() + ").",
                    "Game installed: version " + pi.versionName + " (code " + pi.getLongVersionCode() + ").");
        } catch (Exception e) {
            return Lang.t("Игра не установлена. Положите оригинальные APK из Google Play (base.apk и split_config.arm64_v8a.apk) в папку выше "
                            + "и установите игру мостом-установщиком (MC5-Bridge-<версия>.apk).",
                    "The game is not installed. Put the original APKs from Google Play (base.apk and split_config.arm64_v8a.apk) in the folder above "
                            + "and install the game with the installer bridge (MC5-Bridge-<version>.apk).");
        }
    }

    private void showServer() {
        if (serverInfo == null) return;
        notifyInfo.setVisibility(ServerService.notificationsAllowed(this) ? View.GONE : View.VISIBLE);
        StringBuilder sb = new StringBuilder();
        if (settings.custom()) {
            String a = settings.get(Settings.SERVER_ADDR);
            sb.append(Settings.validIpv4(a) ? Lang.t("Игра подключится к серверу " + a + " (встроенный не запускается)",
                    "The game will connect to the server " + a + " (the built-in one does not start)")
                    : Lang.t("Введите IPv4-адрес сервера", "Enter the server's IPv4 address"));
        } else {
            sb.append(Lang.t("Встроенный сервер: 127.0.0.1:18080 (только этот телефон)", "Built-in server: 127.0.0.1:18080 (this phone only)"));
            if (settings.on(Settings.SERVER_LAN)) {
                sb.setLength(0);
                sb.append(Lang.t("Встроенный сервер виден в сети", "The built-in server is visible on the network"));
                java.util.List<String> ips = ServerService.addresses();
                if (ips.isEmpty()) sb.append(Lang.t("\nПодключитесь к Wi-Fi: адрес появится здесь", "\nConnect to Wi-Fi: the address will show here"));
                for (String ip : ips) sb.append(Lang.t("\nНа втором телефоне введите адрес: ", "\nOn the second phone enter the address: ")).append(ip);
            }
        }
        if (Backend.started()) sb.append(Lang.t("\nСейчас работает: ", "\nRunning now: ")).append(Backend.key());
        if (!Backend.error().isEmpty()) sb.append("\n").append(Backend.error());
        serverInfo.setText(sb.toString());
    }

    private void applyCustomState() {
        if (serverAddr == null) return;
        boolean on = settings.custom();
        serverAddr.setEnabled(on);
        serverAddr.setAlpha(on ? 1f : 0.4f);
    }

    private boolean save() {
        if (settings.custom() && !Settings.validIpv4(settings.get(Settings.SERVER_ADDR))) {
            Toast.makeText(this, Lang.t("Введите IPv4-адрес сервера, например 192.168.1.20", "Enter the server's IPv4 address, for example 192.168.1.20"),
                    Toast.LENGTH_LONG).show();
            return false;
        }
        if (!settings.save(this)) {
            Toast.makeText(this, Lang.t("Не удалось сохранить настройки", "Could not save the settings"), Toast.LENGTH_LONG).show();
            return false;
        }
        return true;
    }

    private void askAccess() {
        if (asked) return;
        asked = true;
        new AlertDialog.Builder(this)
                .setTitle(Lang.t("Доступ ", "Access ") + Storage.accessTo())
                .setMessage(Lang.t("Чтобы брать оригинальные файлы игры и данные из удобной папки\n" + Storage.shared(this).getPath()
                                + "\nприложению нужен доступ " + Storage.accessTo() + ".",
                        "To take the original game files and data from a convenient folder\n" + Storage.shared(this).getPath()
                                + "\nthe app needs access " + Storage.accessTo() + "."))
                .setPositiveButton(Lang.t("Разрешить", "Allow"), (d, w) -> Storage.requestAccess(this, 2))
                .setNegativeButton(Lang.t("Позже", "Later"), null)
                .show();
    }

    private void showLog() {
        startActivity(new Intent(this, LogActivity.class));
    }

    // ------------------------------------------------------------ play

    /** Starts the backend (off the UI thread), waits until it answers, then starts the game. */
    private void play() {
        if (Storage.combined(this) && DataImport.pending(this)) { importData(); return; }
        if (GameWatch.running()) { launchGame(); return; }              // the game is open: back to it, a second one would close itself
        if (GameWatch.ended()) {                                         // the game ran in this process and was closed: only a new process starts it
            new AlertDialog.Builder(this).setMessage(Lang.t("Игра была закрыта, а мост остался работать. Мост перезапустится — если экран не откроется сам, "
                            + "откройте приложение и нажмите «Играть».",
                    "The game was closed while the bridge kept running. The bridge will restart; if its screen does not open by itself, "
                            + "open the app and tap “Play”.")).setCancelable(false)
                    .setPositiveButton("OK", (d, w) -> Backend.restartProcess(getApplicationContext())).show();
            return;
        }
        busy = new AlertDialog.Builder(this).setTitle(settings.custom() ? Lang.t("Подключение", "Connecting") : Lang.t("Запуск", "Starting"))
                .setMessage(settings.custom() ? Lang.t("Подключаюсь к серверу ", "Connecting to the server ") + settings.get(Settings.SERVER_ADDR) + "…"
                        : Lang.t("Запускаю сервер…", "Starting the server…")).setCancelable(false).create();
        busy.show();
        final Settings s = settings;
        new Thread(() -> {
            String err = Backend.start(getApplicationContext(), s);
            if ("restart".equals(err)) {
                runOnUiThread(() -> {
                    busy.setMessage(Lang.t("Настройки сервера изменены, мост перезапускается. Нажмите «Играть» ещё раз.",
                            "The server settings changed; the bridge is restarting. Tap “Play” again."));
                    new android.os.Handler().postDelayed(() -> Backend.restartProcess(getApplicationContext()), 800);
                });
                return;
            }
            if (err != null) {
                BridgeLog.i(getApplicationContext(), Lang.t("Не запущено: ", "Not started: ") + err);
                runOnUiThread(() -> { busy.dismiss(); refresh(); showMessage(err); });
                return;
            }
            ServerService.start(getApplicationContext(), s);
            long end = System.currentTimeMillis() + (s.custom() ? 6000 : 180000);
            boolean ok = false;
            while (System.currentTimeMillis() < end && !(ok = Backend.ready(s))) {
                try { Thread.sleep(500); } catch (InterruptedException ignored) { }
                if (!s.custom() && !PyHost.running()) break;
            }
            final boolean ready = ok;
            BridgeLog.i(getApplicationContext(), ready ? Lang.t("Сервер отвечает, запускаю игру", "Server answers, starting the game")
                    : Lang.t("Сервер не ответил", "Server did not answer") + (s.custom() ? " (" + s.get(Settings.SERVER_ADDR) + ")" : ""));
            runOnUiThread(() -> {
                busy.dismiss();
                refresh();
                if (!ready) {
                    showMessage(s.custom() ? Lang.t("Сервер " + s.get(Settings.SERVER_ADDR) + " не отвечает на порту 18080. Проверьте адрес и что сервер запущен.",
                                    "The server " + s.get(Settings.SERVER_ADDR) + " does not answer on port 18080. Check the address and that the server is running.")
                            : Lang.t("Встроенный сервер не запустился. Журнал: «Показать журнал сервера».", "The built-in server did not start. See “Show server log”."));
                    return;
                }
                launchGame();
            });
        }, "bridge-play").start();
    }

    /** First start: the game data from the BridgeGames folder goes to where the game reads it (DataImport), then the normal start. */
    private void importData() {
        final TextView msg = new TextView(this);
        msg.setPadding(px(24), px(16), px(24), px(8));
        msg.setText(Lang.t("Переношу данные игры (кэш)…", "Moving the game data (cache)…"));
        busy = new AlertDialog.Builder(this).setTitle(Lang.t("Первый запуск", "First start")).setView(msg).setCancelable(false).create();
        busy.show();
        new Thread(() -> {
            try {
                BridgeLog.session(getApplicationContext(), Lang.t("игра, первый запуск", "game, first start"));
                BridgeLog.i(getApplicationContext(), Lang.t("Переношу кэш игры", "Moving the game cache"));
                final long[] last = {0};
                DataImport.run(getApplicationContext(), (done, total) -> {
                    long now = System.currentTimeMillis();
                    if (now - last[0] < 300) return;
                    last[0] = now;
                    runOnUiThread(() -> msg.setText(Lang.t("Переношу данные игры: " + done / (1024 * 1024) + " из " + total / (1024 * 1024) + " МБ",
                            "Moving the game data: " + done / (1024 * 1024) + " of " + total / (1024 * 1024) + " MB")));
                });
                BridgeLog.i(getApplicationContext(), Lang.t("Кэш перенесён", "Cache moved"));
                // the game's own SharedPreferences were already read when this process started: restart so that it sees the imported files
                runOnUiThread(() -> {
                    busy.dismiss();
                    // Android 14+ does not let a background alarm start the screen again: the player opens the app himself
                    new AlertDialog.Builder(this).setTitle(Lang.t("Данные скопированы", "Data copied"))
                            .setMessage(Lang.t("Приложение закроется. Откройте его снова и нажмите «Играть».", "The app will close. Open it again and tap “Play”."))
                            .setCancelable(false)
                            .setPositiveButton("OK", (d, w) -> android.os.Process.killProcess(android.os.Process.myPid())).show();
                });
            } catch (Exception e) {
                BridgeLog.e(getApplicationContext(), Lang.t("Не удалось перенести кэш игры", "Could not move the game cache"), e);
                runOnUiThread(() -> { busy.dismiss(); showMessage(Lang.t("Не удалось скопировать данные игры: ", "Could not copy the game data: ") + e.getMessage()); });
            }
        }, "bridge-data").start();
    }

    private void launchGame() {
        Activity open = GameWatch.screen();   // on foldables it is MainActivityMSDuo: bring that one to the front
        Intent i = Storage.combined(this)
                ? new Intent().setClassName(getPackageName(), open != null ? open.getClass().getName() : Storage.GAME_PACKAGE + ".MainActivity")
                : getPackageManager().getLaunchIntentForPackage(Storage.GAME_PACKAGE);
        if (i == null) {
            showMessage(Lang.t("Сервер работает, но игра не установлена.\n", "The server is running, but the game is not installed.\n") + gameState());
            return;
        }
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);   // a running game comes to the front
        startActivity(i);
    }

    /**
     * Русский / English: the bridge's language (its screens, notification, mc5.log); the game keeps its own. Until the player picks one it follows the
     * system ({@link Lang}). A pick is saved at once (only the language: the other unsaved changes stay unsaved and survive the recreate).
     */
    private View languages() {
        RadioGroup g = new RadioGroup(this);
        g.setOrientation(LinearLayout.HORIZONTAL);
        g.setPadding(0, px(6), 0, 0);
        final String[] codes = {Lang.RU, Lang.EN};
        String[] names = {"Русский", "English"};
        String current = Lang.ru() ? Lang.RU : Lang.EN;
        for (int i = 0; i < codes.length; i++) {
            RadioButton b = new RadioButton(this);
            b.setId(View.generateViewId());
            b.setTag(codes[i]);
            b.setText(names[i]);
            b.setTextColor(FG);
            b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
            b.setPadding(0, 0, px(24), 0);
            g.addView(b);
            if (codes[i].equals(current)) g.check(b.getId());
        }
        g.setOnCheckedChangeListener((group, id) -> {
            String lang = (String) group.findViewById(id).getTag();
            Settings saved = Settings.load(this);
            saved.v.put(Settings.LANG, lang);
            if (!saved.save(this)) {
                Toast.makeText(this, Lang.t("Не удалось сохранить настройки", "Could not save the settings"), Toast.LENGTH_LONG).show();
                return;
            }
            settings.v.put(Settings.LANG, lang);
            Lang.set(lang);
            keep = settings;
            recreate();
        });
        return g;
    }

    private void showMessage(String m) {
        new AlertDialog.Builder(this).setMessage(m).setPositiveButton("OK", null).show();
    }

    // ------------------------------------------------------------ widgets

    private int px(int v) { return Math.round(v * dp); }

    private TextView text(String s, int sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextColor(color);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        if (bold) t.setTypeface(t.getTypeface(), android.graphics.Typeface.BOLD);
        return t;
    }

    private View section(String title) {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(0, px(22), 0, px(4));
        l.addView(text(title.toUpperCase(), 12, ACCENT, true));
        return l;
    }

    private Button button(String label) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        return b;
    }

    private View toggle(String title, String key, String hint) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.VERTICAL);
        row.setPadding(0, px(10), 0, px(4));
        Switch sw = new Switch(this);
        sw.setText(title);
        sw.setTextColor(FG);
        sw.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        sw.setChecked(settings.on(key));
        sw.setOnCheckedChangeListener((b, on) -> {
            settings.v.put(key, on ? "1" : "0");
            if (key.equals(Settings.SERVER_LAN) && on) ServerService.askNotifications(this);
            if (key.equals(Settings.SERVER_CUSTOM)) applyCustomState();
            showServer();
        });
        row.addView(sw);
        row.addView(text(hint, 12, DIM, false));
        return row;
    }
}
