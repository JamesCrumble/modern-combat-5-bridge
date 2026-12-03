package com.jamescrumble.mc5bridge;

import java.util.Locale;

/**
 * Language of the bridge itself (its screens, dialogs, notification, mc5.log, the patcher's steps): Russian or English.
 * The player picks it in the bridge settings ({@link Settings#LANG}); until then it follows the system: Russian on a Russian system,
 * English on any other. Strings stay next to the code as {@code Lang.t("русский", "English")}: the combined APK carries the game's
 * resources, not the bridge's, so Android string resources are not an option.
 *
 * <p>Only the bridge's own text: the default Locale and the process configuration are not touched, the game (same process) keeps its
 * own language. Plain Java, no Android types: the PC build of the patcher (bridge/pc/PcMain.java) uses it too (system language there).
 */
public final class Lang {
    static final String RU = "ru", EN = "en";

    private static volatile String chosen = "";   // RU, EN, or "" = the system's

    private Lang() {}

    /** The player's choice from the settings ("" or anything else = the system's language). */
    static void set(String lang) {
        chosen = RU.equals(lang) || EN.equals(lang) ? lang : "";
    }

    public static boolean ru() {
        return chosen.isEmpty() ? RU.equals(Locale.getDefault().getLanguage()) : RU.equals(chosen);
    }

    /** The Russian or the English text, by the bridge's language. */
    public static String t(String ru, String en) {
        return ru() ? ru : en;
    }
}
