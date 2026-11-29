/* ptrace_poke: read or write a few bytes in a running process (root, or `run-as <pkg>` on the debuggable build; no lldb).
 *
 * usage:  ptrace_poke <pid> <lib-name-substring> <addr>[@off...] [hexbytes]
 *   addr      virtual address in the library (hex); the start is lib base + addr
 *   @off      follow a pointer: address = *(u64 *)address + off (hex), repeatable (globals that point to objects)
 *   hexbytes  bytes to write there (e.g. 01 or 1f2003d5); without them the tool only prints 16 bytes at the address
 *   find <hex> [max]  instead of an address: addresses of every aligned u64 equal to lib base + hex (a vtable: the objects of a
 *             class) in the writable memory of the process (process_vm_readv, 1 MB blocks), at most max (default 100000)
 *   raw <abs hex addr> <hex len>  instead of an address: the bytes as they are to stdout (adb exec-out; big blocks, process_vm_readv)
 *   scene [depth]  instead of an address: every player's scene tree in one stop (MC5 layout, see scene())
 *   rN        instead of bytes: print N bytes (hex count, up to 0x10000) at the address, 16 per line with the offset
 * Prints the bytes before and after. Code pages are written too (PTRACE_POKEDATA ignores page protection).
 *
 * Examples (libMC5.so 6.0.12a, documentation/development.md):
 *   ptrace_poke <pid> libMC5.so 1bbdf28@9d 01     settings singleton (+0x9d bDetectAllPlayersOnRadar) = 1
 *
 * Only the main thread is stopped, for a moment (PTRACE_SEIZE + PTRACE_INTERRUPT), then detached. Build: tools/build_ptrace_log.sh.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ptrace.h>
#include <sys/uio.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static pid_t pid;

static uint64_t lib_base(const char *name)
{
    char path[64], line[512];
    snprintf(path, sizeof path, "/proc/%d/maps", pid);
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    uint64_t base = 0;
    while (fgets(line, sizeof line, f)) {
        unsigned long long lo, off;
        if (strstr(line, name) && sscanf(line, "%llx-%*llx %*4s %llx", &lo, &off) == 2 && off == 0) { base = lo; break; }
    }
    fclose(f);
    return base;
}

static int peek(uint64_t addr, uint64_t *out)
{
    errno = 0;
    long v = ptrace(PTRACE_PEEKDATA, pid, (void *)(uintptr_t)addr, 0);
    if (errno) return -1;
    *out = (uint64_t)v;
    return 0;
}

static int read_bytes(uint64_t addr, uint8_t *buf, size_t n)
{
    for (size_t i = 0; i < n; ) {
        uint64_t w = (addr + i) & ~7ull, v;
        if (peek(w, &v)) return -1;
        for (size_t k = (addr + i) - w; k < 8 && i < n; k++, i++) buf[i] = (uint8_t)(v >> (8 * k));
    }
    return 0;
}

static int write_bytes(uint64_t addr, const uint8_t *buf, size_t n)
{
    for (size_t i = 0; i < n; ) {
        uint64_t w = (addr + i) & ~7ull, v;
        if (peek(w, &v)) return -1;
        for (size_t k = (addr + i) - w; k < 8 && i < n; k++, i++) {
            v &= ~(0xffull << (8 * k));
            v |= (uint64_t)buf[i] << (8 * k);
        }
        if (ptrace(PTRACE_POKEDATA, pid, (void *)(uintptr_t)w, (void *)v)) return -1;
    }
    return 0;
}

static void dump(const char *what, uint64_t addr, const uint8_t *b, size_t n)
{
    printf("%s %llx:", what, (unsigned long long)addr);
    for (size_t i = 0; i < n; i++) printf(" %02x", b[i]);
    printf("\n");
}

/* libMC5.so 6.0.12a scene layout (documentation/development.md): G = **(base + 0x1b9add8); G+0x1f18 vector<Player*>; Player+0x60 position,
 * Player+0xc8 scene node. Scene node: +0x08 sibling hook (next), +0x20 name (libc++ string), +0x68 world translation, +0xe0 world bbox
 * (min xyz, max xyz), +0xf8 parent, +0x100 head of the children ring (elements are child + 0x08), +0x148 flags (& 7 culling, 0x18 visible). */
static uint64_t q64(uint64_t a) { uint64_t v = 0; peek(a, &v); return v; }
static float f32(uint64_t a) { uint32_t v; uint8_t b[4]; read_bytes(a, b, 4); memcpy(&v, b, 4); float f; memcpy(&f, &v, 4); return f; }

static void node_name(uint64_t nd, char *out, size_t cap)
{
    uint8_t s[24];
    out[0] = 0;
    if (read_bytes(nd + 0x20, s, 24)) return;
    size_t n; uint64_t p;
    if (!(s[0] & 1)) { n = s[0] >> 1; if (n > 22) n = 22; memcpy(out, s + 1, n); out[n] = 0; return; }
    memcpy(&n, s + 8, 8); memcpy(&p, s + 16, 8);
    if (n >= cap) n = cap - 1;
    if (read_bytes(p, (uint8_t *)out, n)) n = 0;
    out[n] = 0;
}

static void walk(uint64_t nd, int depth, int maxd)
{
    char name[96];
    node_name(nd, name, sizeof name);
    uint32_t fl = (uint32_t)q64(nd + 0x148);
    printf("%*s%llx %-28s t (%.2f %.2f %.2f) bbox (%.2f %.2f %.2f)-(%.2f %.2f %.2f) fl %x\n", depth * 2, "", (unsigned long long)nd, name,
           f32(nd + 0x68), f32(nd + 0x6c), f32(nd + 0x70), f32(nd + 0xe0), f32(nd + 0xe4), f32(nd + 0xe8), f32(nd + 0xec), f32(nd + 0xf0),
           f32(nd + 0xf4), fl);
    if (depth >= maxd) return;
    uint64_t head = nd + 0x100, h = q64(head);
    for (int k = 0; h && h != head && k < 200; k++, h = q64(h)) walk(h - 8, depth + 1, maxd);
}

static int find(uint64_t value, long max)
{
    char path[64], line[512];
    snprintf(path, sizeof path, "/proc/%d/maps", pid);
    FILE *f = fopen(path, "r");
    if (!f) return 1;
    static uint8_t buf[1 << 20];
    long n = 0;
    while (fgets(line, sizeof line, f) && n < max) {
        unsigned long long lo, hi; char perm[8];
        if (sscanf(line, "%llx-%llx %7s", &lo, &hi, perm) != 3 || perm[0] != 'r' || perm[1] != 'w') continue;
        for (uint64_t a = lo; a < hi && n < max; a += sizeof buf) {
            size_t len = hi - a < sizeof buf ? hi - a : sizeof buf;
            struct iovec l = { buf, len }, r = { (void *)(uintptr_t)a, len };
            if (process_vm_readv(pid, &l, 1, &r, 1, 0) != (ssize_t)len) continue;
            for (size_t o = 0; o + 8 <= len; o += 8) {
                uint64_t v; memcpy(&v, buf + o, 8);
                if (v == value) { printf("%llx\n", (unsigned long long)(a + o)); if (++n >= max) break; }
            }
        }
    }
    fclose(f);
    fprintf(stderr, "%ld found\n", n);
    return 0;
}

static int scene(uint64_t base, int maxd)
{
    uint64_t g = q64(q64(base + 0x1b9add8));
    if (!g) { fprintf(stderr, "no game object\n"); return 1; }
    uint64_t b = q64(g + 0x1f18), e = q64(g + 0x1f20);
    printf("own index %u\n", (unsigned)q64(g + 0x15d0));
    for (unsigned i = 0; b && i < (e - b) / 8 && i < 16; i++) {
        uint64_t p = q64(b + 8 * i), nd = p ? q64(p + 0xc8) : 0;
        if (!nd) continue;
        printf("player %u %llx pos (%.2f %.2f %.2f)\n", i, (unsigned long long)p, f32(p + 0x60), f32(p + 0x64), f32(p + 0x68));
        walk(nd, 1, maxd);
    }
    return 0;
}

int main(int argc, char **argv)
{
    if (argc < 4) { fprintf(stderr, "usage: %s <pid> <lib-substring> <addr>[@off...] [hexbytes]\n", argv[0]); return 2; }
    pid = atoi(argv[1]);
    uint64_t base = lib_base(argv[2]);
    if (!base) { fprintf(stderr, "library %s not found in /proc/%d/maps\n", argv[2], pid); return 1; }

    uint8_t data[256];
    size_t n = 0, rd = 0;
    if (argc > 4 && argv[4][0] == 'r') {
        rd = strtoul(argv[4] + 1, NULL, 16);
        if (!rd || rd > 0x10000) { fprintf(stderr, "bad read size %s\n", argv[4]); return 2; }
    } else if (argc > 4 && strcmp(argv[3], "scene") && strcmp(argv[3], "find") && strcmp(argv[3], "raw")) {
        const char *h = argv[4];
        size_t len = strlen(h);
        if (len % 2 || len / 2 > sizeof data) { fprintf(stderr, "bad hex bytes %s\n", h); return 2; }
        for (size_t i = 0; i < len / 2; i++) {
            unsigned v;
            if (sscanf(h + 2 * i, "%2x", &v) != 1) { fprintf(stderr, "bad hex bytes %s\n", h); return 2; }
            data[n++] = (uint8_t)v;
        }
    }

    if (ptrace(PTRACE_SEIZE, pid, 0, 0)) { fprintf(stderr, "PTRACE_SEIZE %d: %s\n", pid, strerror(errno)); return 1; }
    ptrace(PTRACE_INTERRUPT, pid, 0, 0);
    int st;
    waitpid(pid, &st, __WALL);

    int rc = 0;
    if (!strcmp(argv[3], "raw") && argc > 5) {
        uint64_t a = strtoull(argv[4], NULL, 16), len = strtoull(argv[5], NULL, 16);
        static uint8_t blk[1 << 20];
        while (len) {
            size_t n = len < sizeof blk ? len : sizeof blk;
            struct iovec l = { blk, n }, r = { (void *)(uintptr_t)a, n };
            if (process_vm_readv(pid, &l, 1, &r, 1, 0) != (ssize_t)n) { fprintf(stderr, "cannot read %llx\n", (unsigned long long)a); rc = 1; break; }
            fwrite(blk, 1, n, stdout);
            a += n; len -= n;
        }
        goto out;
    }
    if (!strcmp(argv[3], "find") && argc > 4) {
        rc = find(base + strtoull(argv[4], NULL, 16), argc > 5 ? atol(argv[5]) : 100000);
        goto out;
    }
    if (!strcmp(argv[3], "scene")) {   /* one consistent snapshot of every player's scene tree (game stopped meanwhile) */
        rc = scene(base, argc > 4 ? atoi(argv[4]) : 4);
        goto out;
    }
    char *spec = strdup(argv[3]), *save = NULL;
    char *tok = strtok_r(spec, "@", &save);
    uint64_t addr = base + strtoull(tok, NULL, 16);
    while ((tok = strtok_r(NULL, "@", &save))) {
        uint64_t p;
        if (peek(addr, &p)) { fprintf(stderr, "cannot read pointer at %llx\n", (unsigned long long)addr); rc = 1; goto out; }
        printf("*%llx = %llx\n", (unsigned long long)addr, (unsigned long long)p);
        if (!p) { fprintf(stderr, "null pointer\n"); rc = 1; goto out; }
        addr = p + strtoull(tok, NULL, 16);
    }

    if (rd) {
        static uint8_t big[0x10000];
        if (read_bytes(addr, big, rd)) { fprintf(stderr, "cannot read %llx: %s\n", (unsigned long long)addr, strerror(errno)); rc = 1; goto out; }
        printf("at %llx\n", (unsigned long long)addr);
        for (size_t o = 0; o < rd; o += 16) {
            printf("%04zx:", o);
            for (size_t k = o; k < o + 16 && k < rd; k++) printf(" %02x", big[k]);
            printf("\n");
        }
        goto out;
    }
    uint8_t cur[256];
    size_t show = n ? n : 16;
    if (read_bytes(addr, cur, show)) { fprintf(stderr, "cannot read %llx: %s\n", (unsigned long long)addr, strerror(errno)); rc = 1; goto out; }
    dump(n ? "before" : "bytes", addr, cur, show);
    if (n) {
        if (write_bytes(addr, data, n)) { fprintf(stderr, "cannot write %llx: %s\n", (unsigned long long)addr, strerror(errno)); rc = 1; goto out; }
        read_bytes(addr, cur, n);
        dump("after ", addr, cur, n);
    }
out:
    ptrace(PTRACE_DETACH, pid, 0, 0);
    return rc;
}
