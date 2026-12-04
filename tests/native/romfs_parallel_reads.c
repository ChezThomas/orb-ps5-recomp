#include <sys/resource.h>
#include "svc_fs.c"

enum { files = 300 };
static RFile assets[files];
static char paths[files][32];
static unsigned first, entered, resume;
static pthread_cond_t ready = PTHREAD_COND_INITIALIZER;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;

void pm_init(PMutex* m) { pthread_mutex_init(&m->l, NULL); }
void pm_lock(PMutex* m) { pthread_mutex_lock(&m->l); }
void pm_unlock(PMutex* m) { pthread_mutex_unlock(&m->l); }
void pc_init(PCond* c) { pthread_cond_init(&c->c, NULL); }
void pc_broadcast(PCond* c) { pthread_cond_broadcast(&c->c); }
int pc_wait(PCond* c, PMutex* m, i64 ns) { return pthread_cond_wait(&c->c, &m->l); }
char g_datadir[1024], g_exedir[1024];
int plat_is_dir(const char* path) { return 0; }
u64 plat_file_size(const char* path) { return 0; }
int plat_dir_open(PDir* dir, const char* path) { return -1; }
int plat_dir_next(PDir* dir) { return 0; }
void plat_dir_close(PDir* dir) {}
const char* orbitals_layout_overlay(void) { return NULL; }
void orbitals_layout_overlay_mounted(int mounted) {}
void plat_message(const char* text, int error, int wait) {}
void logf_(int level, const char* text, ...) {}
u64 plat_ns(void) { return 0; }

int orbitals_vm_back_range(uint64_t addr, uint64_t size, int rw) {
    if (addr == (uintptr_t)&first) {
        pthread_mutex_lock(&gate);
        entered = 1;
        pthread_cond_signal(&ready);
        while (!resume) pthread_cond_wait(&ready, &gate);
        pthread_mutex_unlock(&gate);
    }
    return 0;
}

static void* read_first(void* arg) {
    romfs_read(assets[0].off, &first, sizeof first);
    return NULL;
}

static int read_asset(unsigned i) {
    unsigned value = 0;
    if (romfs_read(assets[i].off, &value, sizeof value) || value != i+1) {
        fprintf(stderr, "asset %u returned %u, expected %u\n", i, value, i+1);
        return 4;
    }
    return 0;
}

static int checkpoint(void) {
    FILE* save = fopen("checkpoint.bin", "wb");
    if (!save || fputs("checkpoint", save) == EOF || fclose(save)) return 6;
    save = fopen("checkpoint.bin", "rb");
    char check[16];
    if (!save || !fgets(check, sizeof check, save) || strcmp(check, "checkpoint") || fclose(save)) return 7;
    return 0;
}

int main(int argc, char** argv) {
    struct rlimit limit;
    rlim_t wanted = argc > 1 ? (rlim_t)atoi(argv[1]) : files;
    if (getrlimit(RLIMIT_NOFILE, &limit)) return 2;
    if (limit.rlim_max < wanted) return 77;
    if (argc > 1 || limit.rlim_cur < wanted) {
        limit.rlim_cur = wanted;
        if (setrlimit(RLIMIT_NOFILE, &limit)) return 77;
    }
    /* Model a directory-backed RomFS with one small, identifiable asset per offset. */
    for (unsigned i = 0; i < files; ++i) {
        snprintf(paths[i], sizeof paths[i], "asset-%u.bin", i);
        FILE* file = fopen(paths[i], "wb");
        unsigned value = i+1;
        if (!file || fwrite(&value, sizeof value, 1, file) != 1 || fclose(file)) return 1;
        assets[i] = (RFile){.off=i*16, .size=sizeof value, .path=paths[i]};
    }
    rfiles = assets;
    nrfiles = files;
    rtotal = files*16;
    romfs_init();
    if (argc == 3) {
        /* Fill the cache up to the process limit without requesting another asset. */
        unsigned count = (unsigned)atoi(argv[2]);
        for (unsigned i = 0; i < count; ++i) {
            if (read_asset(i)) return 4;
        }
        return checkpoint();
    }
    pthread_t reader;
    if (pthread_create(&reader, NULL, read_first, NULL)) return 3;
    pthread_mutex_lock(&gate);
    while (!entered) pthread_cond_wait(&ready, &gate);
    pthread_mutex_unlock(&gate);
    int status = 0;
    for (unsigned i = 1; i < files; ++i) {
        status = read_asset(i);
        if (status) break;
    }
    pthread_mutex_lock(&gate);
    resume = 1;
    pthread_cond_signal(&ready);
    pthread_mutex_unlock(&gate);
    pthread_join(reader, NULL);
    if (first != 1) { fprintf(stderr, "first asset returned %u, expected 1\n", first); return 5; }
    if (!status && argc == 2) return checkpoint();
    return status;
}
