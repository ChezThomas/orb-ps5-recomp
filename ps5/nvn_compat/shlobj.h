/*
 * orbitals-ps5-recomp — PS5 shlobj.h shim for runtime/nvn/.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef SWR_PS5_SHLOBJ_H
#define SWR_PS5_SHLOBJ_H
#include <windows.h>

#define S_OK 0
typedef int KNOWNFOLDERID;
static const KNOWNFOLDERID FOLDERID_LocalAppData = 1;

static inline HRESULT SHGetKnownFolderPath(const KNOWNFOLDERID *id, DWORD flags, HANDLE tok, PWSTR *out) {
    (void)id; (void)flags; (void)tok;
    const char *p = getenv("NXRT_VK_CACHE_DIR");
    if (!p || !*p) p = ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn/vk";
    size_t n = strlen(p);
    WCHAR *w = (WCHAR *)calloc(n + 1, sizeof(WCHAR));
    if (!w) return -1;
    for (size_t i = 0; i < n; i++) w[i] = (WCHAR)(unsigned char)p[i];
    *out = w;
    return S_OK;
}
#ifdef __cplusplus
static inline HRESULT SHGetKnownFolderPath(const KNOWNFOLDERID &id, DWORD flags, HANDLE tok, PWSTR *out) {
    return SHGetKnownFolderPath(&id, flags, tok, out);
}
#endif
static inline void CoTaskMemFree(void *p) { free(p); }
#endif /* SWR_PS5_SHLOBJ_H */
