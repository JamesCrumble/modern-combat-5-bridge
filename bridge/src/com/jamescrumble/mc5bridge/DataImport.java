package com.jamescrumble.mc5bridge;

import android.content.Context;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;

/**
 * First start of the combined APK (B): the player's game data goes to the places the game reads (A cannot write into the private folder
 * of B, B does it itself). Sources in {@code BridgeGames/<package>/} (documentation/architecture.md):
 * <ul>
 * <li>the cache archive: any {@code .zip} with top folders {@code internal/}, {@code external/}, {@code server-data/} (the name does not matter);
 *     it is unpacked straight to the places, no intermediate copy; read with {@link CacheZip}, not ZipFile (the reason is there);</li>
 * <li>or the folders {@code internal/} (= the game's private folder: files/, shared_prefs/ ...) and {@code external/} (= Android/data/&lt;package&gt;/files).</li>
 * </ul>
 * {@code server-data/} goes to the private {@code files/server-data} of the bridge (the server's reference data, {@link Backend#serverData}).
 * A marker file in files/ keeps the import from running twice; the data is not touched afterwards.
 */
final class DataImport {
    interface Progress {
        void bytes(long done, long total);
    }

    static final String INTERNAL = "internal/", EXTERNAL = "external/", SERVER_DATA = "server-data/";

    private DataImport() {}

    static File marker(Context c) {
        return new File(c.getFilesDir(), ".bridge_data_imported");
    }

    /** The server data unpacked from the cache archive (private). */
    static File privateServerData(Context c) {
        return new File(c.getFilesDir(), "server-data");
    }

    /** The cache archive in the folder: the largest .zip that has internal/, external/ or server-data/ at its top, or null. */
    static File cacheZip(File folder) {
        File[] files = folder == null ? null : folder.listFiles();
        File best = null;
        if (files == null) return null;
        for (File f : files) {
            if (!f.isFile() || !f.getName().toLowerCase(java.util.Locale.ROOT).endsWith(".zip")) continue;
            if (!hasTop(f, INTERNAL) && !hasTop(f, EXTERNAL) && !hasTop(f, SERVER_DATA)) continue;
            if (best == null || f.length() > best.length()) best = f;
        }
        return best;
    }

    /** Does the archive have entries under this top folder? */
    static boolean hasTop(File zip, String top) {
        try (CacheZip z = new CacheZip(zip)) {
            for (CacheZip.Entry e : z.entries()) if (e.name.startsWith(top)) return true;
        } catch (IOException | RuntimeException e) {
            return false;
        }
        return false;
    }

    /**
     * Why no game cache was found, for the player and mc5.log: every entry of the folder, its name in quotes (so stray spaces and double
     * extensions like "….zip.zip" show), and why it was or was not taken.
     */
    static String explain(File folder) {
        File[] files = folder == null ? null : folder.listFiles();
        if (files == null) return Lang.t("Папка " + q(String.valueOf(folder)) + " не читается.", "The folder " + q(String.valueOf(folder)) + " cannot be read.");
        if (files.length == 0) return Lang.t("Папка " + q(folder.getPath()) + " пуста.", "The folder " + q(folder.getPath()) + " is empty.");
        java.util.Arrays.sort(files);
        StringBuilder sb = new StringBuilder(Lang.t("Содержимое папки ", "Contents of the folder ") + q(folder.getPath()) + ":");
        for (File f : files) sb.append("\n• ").append(q(f.getName())).append(" — ").append(verdict(f));
        return sb.toString();
    }

    private static String verdict(File f) {
        String name = f.getName(), low = name.toLowerCase(java.util.Locale.ROOT);
        if (f.isDirectory()) {
            if (name.equals("internal") || name.equals("external")) {
                return Lang.t("папка с данными игры вместо архива: берётся при первом запуске", "folder with the game data instead of the archive: taken on the first start");
            }
            if (name.equals("server-data")) {
                return new File(f, "ah/crm.json").isFile() || new File(f, "server-data/ah/crm.json").isFile()
                        ? Lang.t("папка с данными сервера вместо архива: берётся", "folder with the server data instead of the archive: taken")
                        : Lang.t("папка server-data, но в ней нет \"ah/crm.json\": не берётся", "server-data folder without \"ah/crm.json\": not taken");
            }
            return Lang.t("папка, не используется", "folder, not used");
        }
        String size = f.length() + Lang.t(" байт", " bytes");
        if (!low.endsWith(".zip")) {
            return Lang.t("файл, ", "file, ") + size + Lang.t(": не архив кэша", ": not a cache archive") + (!low.contains(".zip") ? ""
                    : Lang.t(" (имя не заканчивается на \".zip\" — скачивание не закончено или файл переименован)",
                            " (the name does not end in \".zip\": the download did not finish or the file was renamed)"));
        }
        return "zip, " + size + ": " + problem(f);
    }

    /** What is wrong with this .zip as the cache archive ("подходит" when nothing). */
    private static String problem(File zip) {
        java.util.Set<String> tops = new java.util.TreeSet<>();
        boolean crm = false;
        try (CacheZip z = new CacheZip(zip)) {
            for (CacheZip.Entry e : z.entries()) {
                String n = e.name;
                int i = n.indexOf('/');
                tops.add(i < 0 ? n : n.substring(0, i + 1));
                crm |= n.equals(SERVER_DATA + "ah/crm.json");
            }
        } catch (IOException | RuntimeException e) {
            String why = e.getMessage() != null ? e.getMessage() : e.toString();
            return Lang.t("не открывается как zip: ", "does not open as a zip: ") + why;
        }
        java.util.List<String> missing = new java.util.ArrayList<>();
        for (String t : new String[] {INTERNAL, EXTERNAL, SERVER_DATA}) if (!tops.contains(t)) missing.add(q(t));
        if (missing.isEmpty()) {
            return crm ? Lang.t("подходит", "suitable")
                    : Lang.t("в \"server-data/\" нет \"ah/crm.json\" — архив неполный, скачайте заново.",
                            "\"server-data/\" has no \"ah/crm.json\": the archive is incomplete, download it again.");
        }
        java.util.List<String> seen = new java.util.ArrayList<>();
        for (String t : tops) seen.add(q(t));
        String list = seen.size() <= 8 ? String.join(", ", seen)
                : String.join(", ", seen.subList(0, 8)) + Lang.t(" и ещё ", " and ") + (seen.size() - 8) + Lang.t("", " more");
        return Lang.t("в корне архива нет " + String.join(", ", missing) + "; в корне: " + list
                        + ". Папки \"internal/\", \"external/\", \"server-data/\" должны лежать прямо в корне архива, без папки над ними.",
                "the archive root has no " + String.join(", ", missing) + "; the root has: " + list
                        + ". The folders \"internal/\", \"external/\", \"server-data/\" must be right at the root of the archive, with no folder above them.");
    }

    private static String q(String s) {
        return "\"" + s + "\"";
    }

    /** Is there something to import and has it not been imported yet? */
    static boolean pending(Context c) {
        File folder = Storage.sharedOrNull(c);
        if (folder == null || marker(c).exists()) return false;
        return new File(folder, "internal").isDirectory() || new File(folder, "external").isDirectory() || cacheZip(folder) != null;
    }

    static void run(Context c, Progress p) throws IOException {
        File folder = Storage.sharedOrNull(c);
        if (folder == null) throw new IOException(Lang.t("нет доступа ", "no access ") + Storage.accessTo());
        File extDir = c.getExternalFilesDir(null);
        File zip = cacheZip(folder);
        if (zip != null) {
            unzip(zip, c.getDataDir(), extDir, privateServerData(c), p);
        } else {
            File in = new File(folder, "internal"), ex = new File(folder, "external");
            long total = size(in) + size(ex);
            long[] done = {0};
            if (in.isDirectory()) copyTree(in, c.getDataDir(), done, total, p);
            if (ex.isDirectory() && extDir != null) copyTree(ex, extDir, done, total, p);
        }
        Storage.writeText(marker(c), String.valueOf(System.currentTimeMillis()));
    }

    /** Only the server data of the cache archive (it was put there after the game data had been imported). Returns the folder or null. */
    static File extractServerData(Context c) throws IOException {
        File zip = cacheZip(Storage.sharedOrNull(c));
        if (zip == null || !hasTop(zip, SERVER_DATA)) return null;
        File dst = privateServerData(c);
        Storage.deleteTree(dst);
        unzip(zip, null, null, dst, null);
        return dst;
    }

    /** Unpacks internal/ -> data, external/ -> ext, server-data/ -> sd (a null target skips that part); entries outside a target are refused. */
    private static void unzip(File zip, File data, File ext, File sd, Progress p) throws IOException {
        try (CacheZip z = new CacheZip(zip)) {
            long total = 0, done = 0;
            for (CacheZip.Entry e : z.entries()) {
                if (target(e.name, data, ext, sd) != null && !e.isDirectory()) total += e.size;
            }
            byte[] buf = new byte[1 << 17];
            for (CacheZip.Entry e : z.entries()) {
                File out = target(e.name, data, ext, sd);
                if (out == null) continue;
                if (e.isDirectory()) { out.mkdirs(); continue; }
                out.getParentFile().mkdirs();
                try (InputStream i = z.open(e); FileOutputStream o = new FileOutputStream(out)) {
                    int n;
                    while ((n = i.read(buf)) > 0) {
                        o.write(buf, 0, n);
                        done += n;
                        if (p != null) p.bytes(done, total);
                    }
                }
            }
        }
    }

    private static File target(String name, File data, File ext, File sd) throws IOException {
        File root;
        String rest;
        if (name.startsWith(INTERNAL) && data != null) { root = data; rest = name.substring(INTERNAL.length()); }
        else if (name.startsWith(EXTERNAL) && ext != null) { root = ext; rest = name.substring(EXTERNAL.length()); }
        else if (name.startsWith(SERVER_DATA) && sd != null) { root = sd; rest = name.substring(SERVER_DATA.length()); }
        else return null;
        if (rest.isEmpty()) return null;
        File out = new File(root, rest);
        if (!out.getCanonicalPath().startsWith(root.getCanonicalPath() + File.separator)) return null;   // zip-slip
        return out;
    }

    private static long size(File f) {
        if (f.isFile()) return f.length();
        long n = 0;
        File[] kids = f.listFiles();
        if (kids != null) for (File k : kids) n += size(k);
        return n;
    }

    private static void copyTree(File src, File dst, long[] done, long total, Progress p) throws IOException {
        if (src.isDirectory()) {
            dst.mkdirs();
            File[] kids = src.listFiles();
            if (kids != null) for (File k : kids) copyTree(k, new File(dst, k.getName()), done, total, p);
            return;
        }
        byte[] buf = new byte[1 << 17];
        try (FileInputStream i = new FileInputStream(src); FileOutputStream o = new FileOutputStream(dst)) {
            int n;
            while ((n = i.read(buf)) > 0) {
                o.write(buf, 0, n);
                done[0] += n;
                if (p != null) p.bytes(done[0], total);
            }
        }
    }
}
