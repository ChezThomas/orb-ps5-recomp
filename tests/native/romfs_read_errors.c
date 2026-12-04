#include <errno.h>
#include <pthread.h>
#include <unistd.h>

static int interrupt_once, short_reads, fail_reads;
static unsigned char old_byte;
static int entered, resume;
static pthread_cond_t ready = PTHREAD_COND_INITIALIZER;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static ssize_t test_pread(int fd, void* dst, size_t n, off_t off) {
    if (dst == &old_byte) {
        pthread_mutex_lock(&gate);
        entered = 1;
        pthread_cond_signal(&ready);
        while (!resume) pthread_cond_wait(&ready, &gate);
        pthread_mutex_unlock(&gate);
    }
    if (interrupt_once) { interrupt_once = 0; errno = EINTR; return -1; }
    if (fail_reads) { errno = EIO; return -1; }
    return pread(fd, dst, short_reads && n > 1 ? 1 : n, off);
}
#define pread test_pread
#include "svc_fs.c"

static u8 memory[128];
u8* g_mem = memory;
u64 g_title_id;
void pm_lock(PMutex* m) { pthread_mutex_lock(&m->l); }
void pm_unlock(PMutex* m) { pthread_mutex_unlock(&m->l); }
void pc_broadcast(PCond* c) { pthread_cond_broadcast(&c->c); }
int pc_wait(PCond* c, PMutex* m, i64 ns) { return pthread_cond_wait(&c->c, &m->l); }
int orbitals_vm_back_range(uint64_t a, uint64_t size, int rw) { return 1; }
void logf_(int level, const char* text, ...) {}
u64 plat_ns(void) { return 0; }

static int read_storage(u64 off, u64 size) {
    u64 raw[] = {off, size};
    IpcCtx c = {.cmd = 0, .raw = (const u8*)raw, .raw_size = sizeof raw,
                .nb = 1, .b = {{.addr = 16, .size = 64}}};
    memset(memory + 16, 0xcc, 64);
    return romstorage(NULL, &c);
}

static void put(const char* path, const char* data) {
    FILE* f = fopen(path, "wb");
    size_t n = strlen(data);
    if (!f || fwrite(data, 1, n, f) != n || fclose(f)) abort();
}

static void* read_old(void* unused) {
    return (void*)(intptr_t)romfs_read(16, &old_byte, 1);
}

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "line %d: %s\n", __LINE__, #expr); return 1; } } while (0)
int main(int argc, char** argv) {
    int image = !strcmp(argv[1], "image");
    const char* which = argv[2];
    static RFile files[] = {{.path = "first", .off = 0, .size = 4},
                            {.path = "second", .off = 16, .size = 4}};
    pthread_mutex_init(&g_romlock.l, NULL);
    put("first", "ABCD");
    rfiles = files;
    nrfiles = 2;
    rtotal = 20;
    if (image) {
        put("romfs.bin", "ABCD0123456789abWXYZ");
        rraw = fopen("romfs.bin", "rb");
        CHECK(rraw);
    }

    if (!strcmp(which, "missing")) {
        CHECK(read_storage(0, 20) == FS_NOTFOUND);
        put("second", "WXYZ");
        CHECK(read_storage(16, 4) == 0 && !memcmp(memory + 16, "WXYZ", 4));
    } else if (!strcmp(which, "truncated")) {
        const char* path = image ? "romfs.bin" : "second";
        put(path, image ? "ABCD0123456789abQ" : "Q");
        CHECK(read_storage(16, 4) == RC(2,4704));
        put(image ? path : "restored", image ? "ABCD0123456789abWXYZ" : "WXYZ");
        if (!image) CHECK(rename("restored", path) == 0);
        CHECK(read_storage(16, 4) == 0 && !memcmp(memory + 16, "WXYZ", 4));
        CHECK(read_storage(16, 1) == 0 && memory[16] == 'W');
    } else if (!strcmp(which, "pinned")) {
        put("second", "Q");
        pthread_t reader;
        CHECK(pthread_create(&reader, NULL, read_old, NULL) == 0);
        pthread_mutex_lock(&gate);
        while (!entered) pthread_cond_wait(&ready, &gate);
        pthread_mutex_unlock(&gate);
        CHECK(read_storage(16, 4) == RC(2,4704));
        put("restored", "WXYZ");
        CHECK(rename("restored", "second") == 0);
        CHECK(read_storage(16, 1) == 0 && memory[16] == 'W');
        pthread_mutex_lock(&gate);
        resume = 1;
        pthread_cond_signal(&ready);
        pthread_mutex_unlock(&gate);
        void* result;
        CHECK(pthread_join(reader, &result) == 0 && !result && old_byte == 'Q');
        CHECK(read_storage(16, 4) == 0 && !memcmp(memory + 16, "WXYZ", 4));
    } else if (!strcmp(which, "partial")) {
        put("second", "WXYZ");
        interrupt_once = short_reads = 1;
        CHECK(read_storage(0, 20) == 0);
        CHECK(!memcmp(memory + 16, "ABCD", 4) && !memcmp(memory + 32, "WXYZ", 4));
        if (!image) for (int i = 4; i < 16; ++i) CHECK(memory[16+i] == 0);
        CHECK(read_storage(19, 4) == 0 && memory[16] == 'Z' && memory[17] == 0xcc);
        CHECK(read_storage(20, 1) == 0 && memory[16] == 0xcc);
        CHECK(read_storage(21, 1) != 0);
    } else if (!strcmp(which, "io-error")) {
        fail_reads = 1;
        CHECK(read_storage(0, 4) == RC(2,5000));
        fail_reads = 0;
        CHECK(read_storage(0, 4) == 0 && !memcmp(memory + 16, "ABCD", 4));
    } else return 2;
    return 0;
}
