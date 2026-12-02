/* Diagnostic-only Linux ABI trace; never ship or merge into the product. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#define CAP 262144u
struct ProbeEvent { uint64_t seq, kind, widget, caller; };
struct ProbeEvent morv_ring[CAP];
uint64_t morv_next, morv_styles, morv_qss, morv_dtor;
static _Thread_local unsigned active;

enum { QSS_BEGIN=1, QSS_END, STYLE_IN, STYLE_OUT, D0_IN, D0_OUT,
       D1_IN, D1_OUT, D2_IN, D2_OUT };

static void record(unsigned kind, const void *widget, const void *caller)
{
    uint64_t n = __atomic_fetch_add(&morv_next, 1, __ATOMIC_RELAXED);
    morv_ring[n % CAP] = (struct ProbeEvent){n, kind, (uintptr_t)widget, (uintptr_t)caller};
}

void morv_reset(void)
{
    morv_next = morv_styles = morv_qss = morv_dtor = 0;
}

static void *resolve(const char *symbol)
{
    void *p = dlsym(RTLD_NEXT, symbol);
    if (!p) {
        void *h = dlopen("libQt6Widgets.so.6", RTLD_LAZY | RTLD_NOLOAD);
        if (h) {
            p = dlsym(h, symbol);
            dlclose(h);
        }
    }
    if (!p) {
        fprintf(stderr, "PROBE_RESOLUTION_FAILED %s\n", symbol);
        _exit(125);
    }
    return p;
}

void probe_qss(void *app, const void *sheet) __asm__("_ZN12QApplication13setStyleSheetERK7QString");
void probe_qss(void *app, const void *sheet)
{
    static void (*real)(void *, const void *);
    if (!real) real = resolve("_ZN12QApplication13setStyleSheetERK7QString");
    ++active;
    ++morv_qss;
    record(QSS_BEGIN, app, __builtin_return_address(0));
    real(app, sheet);
    record(QSS_END, app, __builtin_return_address(0));
    --active;
}

void *probe_style(const void *widget) __asm__("_ZNK7QWidget5styleEv");
void *probe_style(const void *widget)
{
    static void *(*real)(const void *);
    if (!real) real = resolve("_ZNK7QWidget5styleEv");
    if (active) {
        ++morv_styles;
        record(STYLE_IN, widget, __builtin_return_address(0));
    }
    void *result = real(widget);
    if (active) record(STYLE_OUT, widget, result);
    return result;
}

#define DTOR(fn, symbol, enter, leave) \
    void fn(void *widget) __asm__(symbol); \
    void fn(void *widget) { \
        static void (*real)(void *); \
        if (!real) real = resolve(symbol); \
        ++morv_dtor; \
        record(enter, widget, __builtin_return_address(0)); \
        real(widget); \
        record(leave, widget, __builtin_return_address(0)); \
    }
DTOR(probe_d0, "_ZN7QWidgetD0Ev", D0_IN, D0_OUT)
DTOR(probe_d1, "_ZN7QWidgetD1Ev", D1_IN, D1_OUT)
DTOR(probe_d2, "_ZN7QWidgetD2Ev", D2_IN, D2_OUT)
