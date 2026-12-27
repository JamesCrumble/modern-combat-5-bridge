package com.jamescrumble.mc5bridge;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.util.TypedValue;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.jamescrumble.mc5bridge.patch.Keys;
import com.jamescrumble.mc5bridge.patch.Patcher;

import java.io.File;
import java.io.IOException;

/**
 * The installer (A, documentation/architecture.md): takes the original game files from {@code BridgeGames/<package of the game>/} (base.apk, split_config.arm64_v8a.apk),
 * builds the combined APK B on the phone with the same patcher as the PC build, signs it with the key of this device
 * ({@code patched-apk.key} in the same folder), installs it and offers to remove itself. B (package of the game) has its own screen and the server.
 * Language: the system's ({@link Lang}); the choice in the settings belongs to B.
 */
public final class SetupActivity extends Activity {
    private static final int BG = 0xFF12161A, FG = 0xFFE6E6E6, DIM = 0xFF9AA4AD, WARN = 0xFFFFB74D;

    private TextView info, steps;
    private Button go;
    private float dp;
    private boolean busy;
    private File builtApk;
    private Runnable afterUninstall;
    private long viewSince;     // the APK was given to the system installer at this time (0: not); its result is seen by the package itself

    @Override protected void onCreate(Bundle state) {
        setTheme(android.R.style.Theme_Material_NoActionBar);
        super.onCreate(state);
        BridgeLog.hookCrashes(this);
        getWindow().setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(0xFF000000));
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);
        dp = getResources().getDisplayMetrics().density;
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(px(20), px(16), px(20), px(24));
        col.addView(text(Lang.t("Modern Combat 5 — установка", "Modern Combat 5 — installer"), 22, FG, true));
        col.addView(text(Lang.t("Положите в папку ниже два APK игры из Google Play и архив кэша, нажмите «Установить игру». Мост подготовит игру на этом телефоне.",
                "Put the two game APKs from Google Play and the cache archive in the folder below and tap “Install game”. The bridge prepares the game on this phone."),
                13, DIM, false));
        info = text("", 14, FG, false);
        info.setPadding(0, px(14), 0, 0);
        info.setTextIsSelectable(true);
        col.addView(info);
        steps = text("", 13, DIM, false);
        steps.setPadding(0, px(14), 0, 0);
        col.addView(steps);
        ScrollView sv = new ScrollView(this);
        sv.addView(col, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        go = new Button(this);
        go.setText(Lang.t("Установить игру", "Install game"));
        go.setOnClickListener(v -> start());
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);
        root.addView(sv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMargins(px(20), px(6), px(20), px(10));
        root.addView(go, lp);
        setContentView(root);
        ServerService.askNotifications(this);
    }

    @Override protected void onResume() {
        super.onResume();
        if (viewSince != 0 && installedSince(viewSince)) installDone();
        refresh();
    }

    @Override public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        if (code == 2) Storage.afterRequest(this);   // 2: storage (Storage.requestAccess); 3: notifications
        refresh();
    }

    private int px(int v) { return Math.round(v * dp); }

    private TextView text(String s, int sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextColor(color);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        if (bold) t.setTypeface(t.getTypeface(), android.graphics.Typeface.BOLD);
        return t;
    }

    private PackageInfo installed() {
        try {
            return getPackageManager().getPackageInfo(Storage.GAME_PACKAGE, 0);
        } catch (Exception e) {
            return null;
        }
    }

    private boolean installedSince(long t) {
        PackageInfo pi = installed();
        return pi != null && pi.lastUpdateTime >= t;
    }

    private void refresh() {
        StringBuilder sb = new StringBuilder();
        File folder = Storage.shared(this);
        sb.append(Lang.t("Папка: ", "Folder: ")).append(folder.getPath()).append('\n');
        if (!Storage.hasAccess(this)) {
            sb.append(Lang.t("Нет доступа " + Storage.accessTo() + " — он нужен, чтобы брать файлы из этой папки. Нажмите «Установить игру», чтобы разрешить.\n",
                    "No access " + Storage.accessTo() + ": it is needed to take the files from this folder. Tap “Install game” to allow it.\n"));
        } else {
            folder.mkdirs();                    // the player puts the files here: the folder must exist once access is granted
            File[] apks = Storage.gameApks(folder);
            sb.append(line(apks[0], Lang.t("base.apk (APK игры)", "base.apk (game APK)")));
            sb.append(line(apks[1], Lang.t("split_config.arm64_v8a.apk (библиотеки игры)", "split_config.arm64_v8a.apk (game libraries)")));
            File zip = DataImport.cacheZip(folder);
            boolean dirs = new File(folder, "internal").isDirectory() || new File(folder, "external").isDirectory();
            sb.append(zip != null ? Lang.t("✓ кэш игры: ", "✓ game cache: ") + zip.getName() + " (" + zip.length() / (1024 * 1024) + Lang.t(" МБ)\n", " MB)\n")
                    : dirs ? Lang.t("✓ данные игры (internal/, external/)\n", "✓ game data (internal/, external/)\n")
                    : Lang.t("✗ нет кэша игры (MC5-cache-….zip) — см. INSTALL.txt\n", "✗ no game cache (MC5-cache-….zip), see INSTALL.txt\n") + DataImport.explain(folder) + "\n");
            if (zip == null && Backend.serverData(folder, null, null) == null) {
                sb.append(Lang.t("✗ нет данных сервера (они в архиве кэша) — см. INSTALL.txt\n", "✗ no server data (it is in the cache archive), see INSTALL.txt\n"));
            }
            sb.append(new File(folder, "patched-apk.key").isFile() ? Lang.t("✓ ключ подписи (patched-apk.key)\n", "✓ signing key (patched-apk.key)\n")
                    : Lang.t("· ключ подписи будет создан\n", "· a signing key will be created\n"));
        }
        PackageInfo pi = installed();
        sb.append(pi == null ? Lang.t("Игра не установлена.", "The game is not installed.")
                : Lang.t("Игра установлена: версия ", "Game installed: version ") + pi.versionName + ".");
        info.setText(sb.toString());
        go.setEnabled(!busy);
    }

    private static String line(File f, String name) {
        return f != null && f.isFile() ? "✓ " + name + ": " + f.getName() + " (" + f.length() / (1024 * 1024) + Lang.t(" МБ)\n", " MB)\n")
                : Lang.t("✗ нет ", "✗ no ") + name + "\n";
    }

    private void log(final String m) {
        BridgeLog.i(getApplicationContext(), Lang.t("[установка] ", "[install] ") + m);
        runOnUiThread(() -> steps.setText(steps.getText() + (steps.length() > 0 ? "\n" : "") + m));
    }

    private void start() {
        if (busy) return;
        if (!Storage.hasAccess(this)) { Storage.requestAccess(this, 2); return; }
        File folder = Storage.shared(this);
        File[] apks = Storage.gameApks(folder);
        final File base = apks[0], arm = apks[1];
        if (base == null || arm == null) {
            new AlertDialog.Builder(this).setMessage(Lang.t("В папке\n" + folder.getPath() + "\nдолжны лежать два APK игры Modern Combat 5 6.0.12a из Google Play: "
                            + "основной (base.apk) и split_config.arm64_v8a.apk. Имена файлов не важны.",
                    "The folder\n" + folder.getPath() + "\nmust hold the two APKs of Modern Combat 5 6.0.12a from Google Play: "
                            + "the main one (base.apk) and split_config.arm64_v8a.apk. The file names do not matter."))
                    .setPositiveButton("OK", null).show();
            return;
        }
        if (!getPackageManager().canRequestPackageInstalls()) {       // asked before the long build, not after it
            new AlertDialog.Builder(this).setTitle(Lang.t("Нужно разрешение", "Permission needed"))
                    .setMessage(Lang.t("Чтобы поставить подготовленную игру, разрешите этому приложению устанавливать приложения (один раз). "
                                    + "Откроется окно настроек; включите переключатель и вернитесь назад.",
                            "To install the prepared game, allow this app to install apps (once). "
                                    + "The settings screen opens: turn the switch on and go back."))
                    .setPositiveButton(Lang.t("Открыть настройки", "Open settings"), (d, w) -> startActivity(new Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:" + getPackageName()))))
                    .setNegativeButton(Lang.t("Отмена", "Cancel"), null).show();
            return;
        }
        final boolean haveB = installed() != null;
        final File keyFile = new File(folder, "patched-apk.key");
        if (haveB && !keyFile.isFile()) {
            new AlertDialog.Builder(this).setTitle(Lang.t("Ключ подписи не найден", "Signing key not found"))
                    .setMessage(Lang.t("Игра уже установлена, но файла patched-apk.key нет. Новую версию можно поставить только после удаления установленной, "
                                    + "и сохранения игры могут не подхватиться.\n\nПродолжить?",
                            "The game is already installed, but there is no patched-apk.key. The new version can only be installed after removing the "
                                    + "installed one, and the game's saves may not carry over.\n\nContinue?"))
                    .setPositiveButton(Lang.t("Продолжить", "Continue"), (d, w) -> build(base, arm, keyFile, true))
                    .setNegativeButton(Lang.t("Отмена", "Cancel"), null).show();
            return;
        }
        build(base, arm, keyFile, false);
    }

    private void build(final File base, final File arm, final File keyFile, final boolean removeOld) {
        busy = true;
        viewSince = 0;
        go.setEnabled(false);
        steps.setText("");
        BridgeLog.session(getApplicationContext(), Lang.t("установщик", "installer"));
        BridgeLog.i(getApplicationContext(), Lang.t("[установка] APK игры: ", "[install] game APKs: ") + base.getName() + " (" + base.length() + Lang.t(" Б), ", " B), ")
                + arm.getName() + " (" + arm.length() + Lang.t(" Б)", " B)"));
        new Thread(() -> {
            try {
                Keys keys;
                if (keyFile.isFile()) {
                    keys = Keys.load(keyFile);
                } else {
                    log(Lang.t("Создаю ключ подписи", "Creating the signing key"));
                    keys = Keys.create("MC5 Bridge");
                    keys.save(keyFile);
                }
                File out = ApkProvider.apk(this);
                Patcher.Options o = new Patcher.Options();
                o.vars = Patcher.defaultVars(Storage.GAME_PACKAGE);
                Patcher.build(base, arm, new File(getApplicationInfo().sourceDir), out, new File(getCacheDir(), "patch"), keys,
                        name -> readAsset("patch/" + name), o, this::log);
                builtApk = out;
                runOnUiThread(() -> { if (removeOld) uninstallOld(); else install(); });
            } catch (Throwable t) {
                BridgeLog.e(getApplicationContext(), Lang.t("[установка] Ошибка сборки игры", "[install] Building the game failed"), t);
                runOnUiThread(() -> steps.setText(steps.getText() + Lang.t("\nОшибка: ", "\nError: ") + t.getMessage()));
                runOnUiThread(() -> { busy = false; refresh(); });
            }
        }, "bridge-patch").start();
    }

    private String readAsset(String name) throws IOException {
        try (java.io.InputStream in = getAssets().open(name)) {
            java.io.ByteArrayOutputStream o = new java.io.ByteArrayOutputStream();
            byte[] b = new byte[8192];
            int n;
            while ((n = in.read(b)) > 0) o.write(b, 0, n);
            return o.toString("UTF-8");
        }
    }

    private void uninstallOld() {
        log(Lang.t("Удаляю установленную игру (подтвердите в окне Android)", "Removing the installed game (confirm in the Android dialog)"));
        afterUninstall = this::install;
        Intent i = new Intent(Intent.ACTION_UNINSTALL_PACKAGE, Uri.parse("package:" + Storage.GAME_PACKAGE));
        i.putExtra(Intent.EXTRA_RETURN_RESULT, true);
        startActivityForResult(i, 7);
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code == 8 && viewSince != 0) {
            if (installedSince(viewSince)) installDone();
            else log(Lang.t("Игра не установлена. Если окно установки не появилось или снова отказ: включите «Для разработчиков», "
                            + "отключите там «Оптимизацию MIUI», перезагрузите телефон и нажмите «Установить игру» ещё раз.",
                    "The game is not installed. If no install window appeared or it was refused again: turn on Developer options, "
                            + "switch off “MIUI optimization” there, restart the phone and tap “Install game” again."));
            busy = false;
            refresh();
            return;
        }
        if (code == 7) {
            if (installed() == null && afterUninstall != null) { Runnable r = afterUninstall; afterUninstall = null; r.run(); }
            else { log(Lang.t("Удаление отменено, установка остановлена.", "Removal cancelled, installation stopped.")); busy = false; refresh(); }
        }
    }

    private void install() {
        log(Lang.t("Установка (подтвердите в окне Android)", "Installing (confirm in the Android dialog)"));
        try {
            Installer.install(this, builtApk, (ok, msg) -> runOnUiThread(() -> {
                if (!ok && Installer.sessionRefused(msg)) {
                    log(Lang.t("Прошивка не дала мосту установить игру (", "The firmware did not let the bridge install the game (") + msg
                            + Lang.t("). Открываю системный установщик: подтвердите установку в нём", "). Opening the system installer: confirm the installation there"));
                    viewSince = System.currentTimeMillis();
                    try {
                        Installer.installByView(this, 8);
                        return;                         // the APK stays until the next build or a success
                    } catch (RuntimeException e) {      // no installer for the intent
                        viewSince = 0;
                        log(e.toString());
                    }
                }
                if (ok) { installDone(); return; }
                busy = false;
                builtApk.delete();
                refresh();
                log(Lang.t("Установка не удалась: ", "Installation failed: ") + msg);
            }));
        } catch (IOException e) {
            log(Lang.t("Ошибка установки: ", "Installation error: ") + e.getMessage());
            busy = false;
            refresh();
        }
    }

    private void installDone() {
        viewSince = 0;
        busy = false;
        ApkProvider.apk(this).delete();
        refresh();
        log(Lang.t("Готово: игра установлена.", "Done: the game is installed."));
        new AlertDialog.Builder(this).setTitle(Lang.t("Игра установлена", "Game installed"))
                        .setMessage(Lang.t("Теперь у игры свой экран моста и сервер. Это приложение-установщик больше не нужно: удалить его? "
                                        + "(Оно понадобится снова только для обновления.)",
                                "The game now has its own bridge screen and server. This installer app is no longer needed: remove it? "
                                        + "(You will only need it again to update.)"))
                        .setPositiveButton(Lang.t("Удалить", "Remove"), (d, w) -> startActivity(new Intent(Intent.ACTION_DELETE, Uri.parse("package:" + getPackageName()))))
                        .setNegativeButton(Lang.t("Оставить", "Keep"), null).show();
    }
}
