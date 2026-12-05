/* Native replay harness (independent of angr): LD_PRELOAD this into the real benchmark binary.
 *
 * A constructor runs after libc is initialised and before main(). It reads a job file
 * ($REPLAY_IN), maps the parameter regions at their fixed addresses (one page each, neighbours
 * unmapped so out-of-region accesses fault), writes the initial bytes of regions and symbolic
 * globals, sets argument registers, calls the function at its absolute address on the real CPU
 * with the real libc, and writes the outcome to $REPLAY_OUT; stdout produced by the function goes
 * to $REPLAY_STDOUT. The process then _exit()s without running main().
 *
 * Job file (text, one item per line):
 *   fn <hexaddr>
 *   reg <name> <hex64>          name in rdi rsi rdx rcx r8 r9
 *   xmm <i> <hex64>             low 64 bits of xmm<i>, upper bits 0
 *   map <hexaddr> <size>        anonymous RW mapping (page multiple)
 *   mem <hexaddr> <hexbytes>    write bytes
 *   dump <hexaddr> <len>        bytes to report after the call
 *   timeout <seconds>
 * Output: "status ok|fault|timeout|exit <code>", "rax <hex>", "rdx <hex>", "xmm0 <hex>", "xmm1 <hex>",
 *         "dump <hexaddr> <hexbytes>" ...
 */
#define _GNU_SOURCE
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <fcntl.h>

struct callregs {
    uint64_t fn, rdi, rsi, rdx, rcx, r8, r9;
    uint64_t xmm[8];
    uint64_t out_rax, out_rdx, out_xmm0, out_xmm1;
};
extern void replay_call(struct callregs *r);

static sigjmp_buf jb;
static volatile int sig_got = 0;
static struct callregs R;
static struct { uint64_t a; size_t n; } dumps[64];
static int ndumps = 0;
static FILE *outf;
static int stdout_fd_saved = -1;
static int retstr_req = 0;

static void onsig(int s) { sig_got = s; siglongjmp(jb, 1); }

static int hexval(int c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static void write_dumps(void) {
    for (int i = 0; i < ndumps; i++) {
        fprintf(outf, "dump %lx ", (unsigned long)dumps[i].a);
        unsigned char *p = (unsigned char *)dumps[i].a;
        for (size_t j = 0; j < dumps[i].n; j++) fprintf(outf, "%02x", p[j]);
        fprintf(outf, "\n");
    }
}

static void on_exit_cb(int code, void *arg) {
    (void)arg;
    fflush(stdout);
    fprintf(outf, "status exit %d\n", code);
    write_dumps();
    fclose(outf);
}

__attribute__((constructor)) static void replay_main(void) {
    const char *in = getenv("REPLAY_IN");
    if (!in) return;
    const char *out = getenv("REPLAY_OUT");
    const char *so = getenv("REPLAY_STDOUT");
    FILE *f = fopen(in, "r");
    if (!f) _exit(90);
    outf = fopen(out, "w");
    if (!outf) _exit(91);
    char *line = NULL; size_t cap = 0; ssize_t n;
    unsigned timeout = 5;
    memset(&R, 0, sizeof R);
    while ((n = getline(&line, &cap, f)) > 0) {
        char kw[16]; unsigned long a = 0, b = 0; char name[16];
        if (sscanf(line, "fn %lx", &a) == 1) R.fn = a;
        else if (sscanf(line, "reg %15s %lx", name, &a) == 2) {
            if (!strcmp(name, "rdi")) R.rdi = a; else if (!strcmp(name, "rsi")) R.rsi = a;
            else if (!strcmp(name, "rdx")) R.rdx = a; else if (!strcmp(name, "rcx")) R.rcx = a;
            else if (!strcmp(name, "r8")) R.r8 = a; else if (!strcmp(name, "r9")) R.r9 = a;
        } else if (sscanf(line, "xmm %lu %lx", &b, &a) == 2) { if (b < 8) R.xmm[b] = a; }
        else if (sscanf(line, "map %lx %lu", &a, &b) == 2) {
            void *p = mmap((void *)a, b, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
            if (p != (void *)a) _exit(92);
        } else if (sscanf(line, "mem %lx", &a) == 1) {
            char *h = strchr(line + 4, ' ');
            if (!h) continue;
            h++;
            unsigned char *dst = (unsigned char *)a;
            while (hexval(h[0]) >= 0 && hexval(h[1]) >= 0) { *dst++ = (unsigned char)(hexval(h[0]) * 16 + hexval(h[1])); h += 2; }
        } else if (sscanf(line, "dump %lx %lu", &a, &b) == 2) {
            if (ndumps < 64) { dumps[ndumps].a = a; dumps[ndumps].n = b; ndumps++; }
        } else if (sscanf(line, "timeout %lu", &a) == 1) timeout = (unsigned)a;
        else if (sscanf(line, "retstr %lu", &a) == 1) retstr_req = (int)a;
        (void)kw;
    }
    fclose(f);
    /* capture the function's stdout */
    fflush(stdout);
    int fd = open(so, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    stdout_fd_saved = dup(1);
    dup2(fd, 1);
    close(fd);
    on_exit(on_exit_cb, NULL);
    /* signals on an alternate stack */
    static char altstack[65536];
    stack_t ss = { .ss_sp = altstack, .ss_size = sizeof altstack, .ss_flags = 0 };
    sigaltstack(&ss, NULL);
    struct sigaction sa; memset(&sa, 0, sizeof sa);
    sa.sa_handler = onsig; sa.sa_flags = SA_ONSTACK | SA_NODEFER;
    sigaction(SIGSEGV, &sa, NULL); sigaction(SIGBUS, &sa, NULL); sigaction(SIGFPE, &sa, NULL);
    sigaction(SIGILL, &sa, NULL); sigaction(SIGALRM, &sa, NULL); sigaction(SIGABRT, &sa, NULL);
    if (sigsetjmp(jb, 1) == 0) {
        alarm(timeout);
        replay_call(&R);
        alarm(0);
        fflush(stdout);
        fprintf(outf, "status ok\n");
        fprintf(outf, "rax %lx\nrdx %lx\nxmm0 %lx\nxmm1 %lx\n", (unsigned long)R.out_rax, (unsigned long)R.out_rdx,
                (unsigned long)R.out_xmm0, (unsigned long)R.out_xmm1);
        if (retstr_req && R.out_rax) {
            /* returned char *: report up to 64 bytes or the terminating NUL (guarded against bad pointers) */
            if (sigsetjmp(jb, 1) == 0) {
                const unsigned char *p = (const unsigned char *)R.out_rax;
                char hex[2 * 64 + 1]; int k = 0;
                for (int i = 0; i < 64 && p[i]; i++) k += sprintf(hex + k, "%02x", p[i]);
                hex[k] = 0;
                fprintf(outf, "retstr %s\n", hex);
            } else {
                fprintf(outf, "retstr-fault %d\n", sig_got);
            }
        }
    } else {
        alarm(0);
        fflush(stdout);
        if (sig_got == SIGALRM) fprintf(outf, "status timeout\n");
        else if (sig_got == SIGABRT) fprintf(outf, "status abort\n");
        else fprintf(outf, "status fault %d\n", sig_got);
    }
    write_dumps();
    fclose(outf);
    _exit(0);
}
