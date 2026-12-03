package com.jamescrumble.mc5bridge;

import java.io.Closeable;
import java.io.EOFException;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.zip.CRC32;
import java.util.zip.Inflater;
import java.util.zip.InflaterInputStream;
import java.util.zip.ZipException;

/**
 * Reader of the cache archive, used instead of {@link java.util.zip.ZipFile} (documentation/architecture.md).
 *
 * <p>Why: the cache archive is 2.1 GiB. Python's zipfile (tools/mk_cache_zip.py) writes the ZIP64 end records once the central directory
 * starts past 2 GiB, but keeps the real values in the 32-bit end record (it writes the 0xFFFFFFFF marker only past 4 GiB). The ZipFile of
 * older Android (native zip_util.c of the OpenJDK 8 line) reads ZIP64 only when it sees that marker, looks for the central directory
 * 76 bytes too far and fails with "invalid CEN header (bad signature)"; the Java ZipFile of OpenJDK 9+ (newer Android) always looks for
 * the ZIP64 locator. This reader does the same on every Android version, so it does not depend on which ZipFile the phone has.
 *
 * <p>It also checks the CRC-32 of every entry while it is read: a download with damaged bytes is reported as such.
 * Methods: stored and deflated; no encryption, no multi-disk archives.
 */
final class CacheZip implements Closeable {
    static final class Entry {
        final String name;
        final int method;
        final long compressedSize, size, crc, localHeader;

        Entry(String name, int method, long compressedSize, long size, long crc, long localHeader) {
            this.name = name;
            this.method = method;
            this.compressedSize = compressedSize;
            this.size = size;
            this.crc = crc;
            this.localHeader = localHeader;
        }

        boolean isDirectory() {
            return name.endsWith("/");
        }
    }

    private static final int EOCD = 0x06054b50, ZIP64_LOCATOR = 0x07064b50, ZIP64_EOCD = 0x06064b50, CEN = 0x02014b50, LOC = 0x04034b50;
    private static final int MAX_CEN = 64 << 20;   // the cache archive has ~50 KB of central directory

    private final RandomAccessFile file;
    private final long length;
    private final List<Entry> entries;

    CacheZip(File f) throws IOException {
        file = new RandomAccessFile(f, "r");
        try {
            length = file.length();
            entries = Collections.unmodifiableList(readCentralDirectory());
        } catch (IOException | RuntimeException e) {
            file.close();
            throw e;
        }
    }

    List<Entry> entries() {
        return entries;
    }

    @Override
    public void close() throws IOException {
        file.close();
    }

    private List<Entry> readCentralDirectory() throws IOException {
        if (length < 22) throw new ZipException(Lang.t("файл короче 22 байт — это не zip", "shorter than 22 bytes, not a zip"));
        // end record: the last 22 bytes plus a comment of up to 64 KB
        int tailLen = (int) Math.min(length, 22 + 0xFFFF);
        long tailPos = length - tailLen;
        byte[] tail = readAt(tailPos, tailLen);
        int e = -1;
        for (int i = tailLen - 22; i >= 0; i--) {
            if (u32(tail, i) == EOCD && i + 22 + u16(tail, i + 20) <= tailLen) { e = i; break; }
        }
        if (e < 0) throw new ZipException(Lang.t("нет конца архива (EOCD) — файл обрезан, скачан не полностью",
                "no end of archive record (EOCD): the file is cut off, the download did not finish"));
        long endPos = tailPos + e;
        if (u16(tail, e + 4) != 0 || u16(tail, e + 6) != 0) throw new ZipException(Lang.t("многотомный архив не поддерживается", "multi-volume archives are not supported"));
        long total = u16(tail, e + 10), cenSize = u32(tail, e + 12), cenOff = u32(tail, e + 16);

        // ZIP64: always looked for, whatever the 32-bit end record says (see the class comment)
        long dirEnd = endPos;
        if (endPos >= 20) {
            byte[] loc = readAt(endPos - 20, 20);
            if (u32(loc, 0) == ZIP64_LOCATOR) {
                long z64 = u64(loc, 8);
                if (z64 < 0 || z64 + 56 > endPos - 20) throw new ZipException(Lang.t("запись ZIP64 указывает за пределы файла — архив повреждён",
                        "the ZIP64 locator points outside the file: the archive is damaged"));
                byte[] r = readAt(z64, 56);
                if (u32(r, 0) != ZIP64_EOCD) throw new ZipException(Lang.t("нет записи ZIP64 там, где она должна быть — архив повреждён",
                        "no ZIP64 end record where the locator points: the archive is damaged"));
                total = u64(r, 32);
                cenSize = u64(r, 40);
                cenOff = u64(r, 48);
                dirEnd = z64;
            }
        }
        if (cenSize > MAX_CEN || total > MAX_CEN / 46) throw new ZipException(Lang.t("каталог архива слишком большой (" + cenSize + " байт) — архив повреждён",
                "central directory too large (" + cenSize + " bytes): the archive is damaged"));
        // data prefixed to the archive (a stub) shifts every offset by the same amount, as ZipFile allows
        long shift = dirEnd - cenSize - cenOff;
        if (shift < 0) throw new ZipException(Lang.t("каталог архива за пределами файла — файл обрезан или повреждён",
                "central directory outside the file: the archive is cut off or damaged"));
        byte[] cen = readAt(cenOff + shift, (int) cenSize);

        List<Entry> list = new ArrayList<>((int) total);
        int p = 0;
        while (list.size() < total) {
            if (p + 46 > cen.length || u32(cen, p) != CEN) {
                throw new ZipException(Lang.t("каталог архива повреждён (запись " + (list.size() + 1) + " из " + total + ")",
                        "central directory damaged (entry " + (list.size() + 1) + " of " + total + ")"));
            }
            int flags = u16(cen, p + 8), method = u16(cen, p + 10);
            long crc = u32(cen, p + 16), csize = u32(cen, p + 20), size = u32(cen, p + 24);
            int nameLen = u16(cen, p + 28), extraLen = u16(cen, p + 30), commentLen = u16(cen, p + 32);
            long loc = u32(cen, p + 42);
            int next = p + 46 + nameLen + extraLen + commentLen;
            if (next > cen.length) throw new ZipException(Lang.t("каталог архива повреждён (запись " + (list.size() + 1) + ")",
                    "central directory damaged (entry " + (list.size() + 1) + ")"));
            String name = new String(cen, p + 46, nameLen, StandardCharsets.UTF_8);
            // ZIP64 extra field: the 64-bit values, in this order, of the fields that are 0xFFFFFFFF
            for (int x = p + 46 + nameLen, xEnd = x + extraLen; x + 4 <= xEnd; ) {
                int id = u16(cen, x), len = u16(cen, x + 2), v = x + 4;
                if (v + len > xEnd) break;
                if (id == 0x0001) {
                    if (size == 0xFFFFFFFFL && v + 8 <= x + 4 + len) { size = u64(cen, v); v += 8; }
                    if (csize == 0xFFFFFFFFL && v + 8 <= x + 4 + len) { csize = u64(cen, v); v += 8; }
                    if (loc == 0xFFFFFFFFL && v + 8 <= x + 4 + len) { loc = u64(cen, v); }
                }
                x += 4 + len;
            }
            if ((flags & 1) != 0) throw new ZipException(Lang.t("файл \"" + name + "\" в архиве зашифрован — не поддерживается", "\"" + name + "\" is encrypted: not supported"));
            if (size < 0 || csize < 0 || loc < 0 || loc + shift + 30 + csize > length) {
                throw new ZipException(Lang.t("файл \"" + name + "\" выходит за конец архива — архив скачан не полностью",
                        "\"" + name + "\" goes past the end of the archive: the download did not finish"));
            }
            list.add(new Entry(name, method, csize, size, crc, loc + shift));
            p = next;
        }
        return list;
    }

    /** The entry's data, unpacked; at its end the size and CRC-32 are checked (ZipException when they do not match). */
    InputStream open(Entry en) throws IOException {
        byte[] h = readAt(en.localHeader, 30);
        if (u32(h, 0) != LOC) throw new ZipException(Lang.t("заголовок файла \"" + en.name + "\" повреждён — скачайте архив заново",
                "local header of \"" + en.name + "\" damaged: download the archive again"));
        long data = en.localHeader + 30 + u16(h, 26) + u16(h, 28);
        if (data + en.compressedSize > length) throw new ZipException(Lang.t("файл \"" + en.name + "\" выходит за конец архива — архив скачан не полностью",
                "\"" + en.name + "\" goes past the end of the archive: the download did not finish"));
        InputStream raw = new Slice(data, en.compressedSize, en.method == 8);
        InputStream body;
        if (en.method == 0) {
            if (en.compressedSize != en.size) throw new ZipException(Lang.t("файл \"" + en.name + "\": размеры в каталоге не совпадают — архив повреждён",
                    "\"" + en.name + "\": sizes in the central directory disagree: the archive is damaged"));
            body = raw;
        } else if (en.method == 8) {
            body = new InflaterInputStream(raw, new Inflater(true), 1 << 16) {
                @Override
                public void close() throws IOException {
                    super.close();
                    inf.end();
                }
            };
        } else {
            throw new ZipException(Lang.t("файл \"" + en.name + "\": метод сжатия " + en.method + " не поддерживается",
                    "\"" + en.name + "\": compression method " + en.method + " is not supported"));
        }
        return new Checked(body, en);
    }

    /** Bytes [pos, pos+len) of the file; a deflated slice gets one extra zero byte at the end, as Inflater(nowrap) may ask for it. */
    private final class Slice extends InputStream {
        private long pos;
        private final long end;
        private boolean pad;

        Slice(long pos, long len, boolean pad) {
            this.pos = pos;
            this.end = pos + len;
            this.pad = pad;
        }

        @Override
        public int read() throws IOException {
            byte[] b = new byte[1];
            return read(b, 0, 1) < 0 ? -1 : b[0] & 0xFF;
        }

        @Override
        public int read(byte[] b, int off, int len) throws IOException {
            if (len == 0) return 0;
            if (pos >= end) {
                if (!pad) return -1;
                pad = false;
                b[off] = 0;
                return 1;
            }
            int n = (int) Math.min(len, end - pos);
            file.seek(pos);
            n = file.read(b, off, n);
            if (n < 0) throw new EOFException(Lang.t("архив закончился раньше времени — скачан не полностью", "the archive ends early: the download did not finish"));
            pos += n;
            return n;
        }
    }

    private static final class Checked extends InputStream {
        private final InputStream in;
        private final Entry en;
        private final CRC32 crc = new CRC32();
        private long count;
        private boolean checked;

        Checked(InputStream in, Entry en) {
            this.in = in;
            this.en = en;
        }

        @Override
        public int read() throws IOException {
            byte[] b = new byte[1];
            return read(b, 0, 1) < 0 ? -1 : b[0] & 0xFF;
        }

        @Override
        public int read(byte[] b, int off, int len) throws IOException {
            int n = in.read(b, off, len);
            if (n > 0) {
                crc.update(b, off, n);
                count += n;
                if (count > en.size) throw new ZipException(Lang.t("файл \"" + en.name + "\" длиннее, чем записано в архиве — архив повреждён",
                        "\"" + en.name + "\" is longer than the archive says: the archive is damaged"));
            } else if (n < 0 && !checked) {
                checked = true;
                if (count != en.size) throw new ZipException(Lang.t("файл \"" + en.name + "\" короче, чем записано в архиве — архив повреждён",
                        "\"" + en.name + "\" is shorter than the archive says: the archive is damaged"));
                if (crc.getValue() != en.crc) {
                    throw new ZipException(Lang.t("файл \"" + en.name + "\" повреждён (не совпала контрольная сумма CRC-32) — архив скачан с ошибками, скачайте заново",
                            "\"" + en.name + "\" is damaged (CRC-32 mismatch): the download has errors, download the archive again"));
                }
            }
            return n;
        }

        @Override
        public void close() throws IOException {
            in.close();
        }
    }

    private byte[] readAt(long pos, int len) throws IOException {
        byte[] b = new byte[len];
        file.seek(pos);
        file.readFully(b);
        return b;
    }

    private static int u16(byte[] b, int i) {
        return (b[i] & 0xFF) | (b[i + 1] & 0xFF) << 8;
    }

    private static long u32(byte[] b, int i) {
        return (u16(b, i) | (long) u16(b, i + 2) << 16) & 0xFFFFFFFFL;
    }

    private static long u64(byte[] b, int i) {
        return u32(b, i) | u32(b, i + 4) << 32;   // > 2^63 comes out negative and is refused by the range checks
    }
}
