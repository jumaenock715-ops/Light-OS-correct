/* SPDX-License-Identifier: Apache-2.0 */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wayland-client.h>
#include "wlr-foreign-toplevel-management-unstable-v1-client-protocol.h"

#define MAX_OUTPUTS 32
#define MAXIMIZED_STATE 0u
#define MINIMIZED_STATE 1u
#define ACTIVE_STATE 2u
#define FULLSCREEN_STATE 3u

struct output_entry { struct wl_output *proxy; uint32_t global_name; char name[128]; bool used; };
struct client_state;
struct window_entry {
    struct client_state *owner;
    bool outputs[MAX_OUTPUTS];
    struct zwlr_foreign_toplevel_handle_v1 *handle;
    uint64_t id;
    char app_id[512];
    char title[1024];
    bool active;
    bool minimized;
    bool maximized;
    bool fullscreen;
    struct window_entry *next;
};
struct client_state {
    struct wl_display *display;
    struct zwlr_foreign_toplevel_manager_v1 *manager;
    struct wl_seat *seat;
    struct window_entry *windows;
    struct output_entry outputs[MAX_OUTPUTS];
    uint64_t next_id;
    bool running;
};

static void json_string(const char *value) {
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)(value ? value : ""); *p; ++p) {
        switch (*p) {
        case '"': fputs("\\\"", stdout); break;
        case '\\': fputs("\\\\", stdout); break;
        case '\b': fputs("\\b", stdout); break;
        case '\f': fputs("\\f", stdout); break;
        case '\n': fputs("\\n", stdout); break;
        case '\r': fputs("\\r", stdout); break;
        case '\t': fputs("\\t", stdout); break;
        default: if (*p < 0x20) printf("\\u%04x", *p); else putchar(*p);
        }
    }
    putchar('"');
}
static struct output_entry *find_output(struct client_state *s, struct wl_output *proxy) {
    for (size_t i = 0; i < MAX_OUTPUTS; ++i)
        if (s->outputs[i].used && s->outputs[i].proxy == proxy) return &s->outputs[i];
    return NULL;
}
static void emit_window(struct client_state *s, const struct window_entry *w) {
    printf("{\"event\":\"window\",\"id\":\"%llu\",\"app_id\":",
           (unsigned long long)w->id);
    json_string(w->app_id);
    fputs(",\"title\":", stdout);
    json_string(w->title);
    fputs(",\"outputs\":[", stdout);
    bool first = true;
    for (size_t i = 0; i < MAX_OUTPUTS; ++i) {
        if (!w->outputs[i] || !s->outputs[i].used) continue;
        if (!first) putchar(',');
        json_string(s->outputs[i].name); first = false;
    }
    printf("],\"active\":%s,\"minimized\":%s,\"maximized\":%s,\"fullscreen\":%s}\n", w->active ? "true" : "false", w->minimized ? "true" : "false", w->maximized ? "true" : "false", w->fullscreen ? "true" : "false");
    fflush(stdout);
}
static void emit_all_windows(struct client_state *s) {
    for (struct window_entry *w = s->windows; w; w = w->next) emit_window(s, w);
}
static void window_title(void *data, struct zwlr_foreign_toplevel_handle_v1 *handle,
                         const char *title) {
    struct window_entry *w = data; (void)handle;
    snprintf(w->title, sizeof(w->title), "%s", title ? title : "");
}
static void window_app_id(void *data, struct zwlr_foreign_toplevel_handle_v1 *handle,
                          const char *app_id) {
    struct window_entry *w = data; (void)handle;
    snprintf(w->app_id, sizeof(w->app_id), "%s", app_id ? app_id : "");
}
static void window_output_enter(void *data, struct zwlr_foreign_toplevel_handle_v1 *handle,
                                struct wl_output *output) {
    struct window_entry *w = data; struct output_entry *o = find_output(w->owner, output);
    (void)handle;
    if (o) { w->outputs[(size_t)(o - w->owner->outputs)] = true; emit_window(w->owner, w); }
}
static void window_output_leave(void *data, struct zwlr_foreign_toplevel_handle_v1 *handle,
                                struct wl_output *output) {
    struct window_entry *w = data; struct output_entry *o = find_output(w->owner, output);
    (void)handle;
    if (o) { w->outputs[(size_t)(o - w->owner->outputs)] = false; emit_window(w->owner, w); }
}
static void window_state(void *data, struct zwlr_foreign_toplevel_handle_v1 *handle,
                         struct wl_array *states) {
    struct window_entry *w = data; (void)handle;
    w->active = w->minimized = w->maximized = w->fullscreen = false;
    uint32_t *state;
    wl_array_for_each(state, states) {
        if (*state == ACTIVE_STATE) w->active = true;
        else if (*state == MINIMIZED_STATE) w->minimized = true;
        else if (*state == MAXIMIZED_STATE) w->maximized = true;
        else if (*state == FULLSCREEN_STATE) w->fullscreen = true;
    }
}
static void window_done(void *data, struct zwlr_foreign_toplevel_handle_v1 *handle) {
    struct window_entry *w = data; (void)handle;
    emit_window(w->owner, w);
}
static void window_closed(void *data, struct zwlr_foreign_toplevel_handle_v1 *handle) {
    struct window_entry *w = data; (void)handle;
    printf("{\"event\":\"closed\",\"id\":\"%llu\"}\n", (unsigned long long)w->id);
    fflush(stdout);
    struct client_state *s = w->owner;
    struct window_entry **link = &s->windows;
    while (*link && *link != w) link = &(*link)->next;
    if (*link == w) *link = w->next;
    w->handle = NULL;
    zwlr_foreign_toplevel_handle_v1_destroy(handle);
    free(w);
}
static void window_parent(void *data, struct zwlr_foreign_toplevel_handle_v1 *handle,
                          struct zwlr_foreign_toplevel_handle_v1 *parent) {
    (void)data; (void)handle; (void)parent;
}
static const struct zwlr_foreign_toplevel_handle_v1_listener window_listener = {
    .title = window_title, .app_id = window_app_id,
    .output_enter = window_output_enter, .output_leave = window_output_leave,
    .state = window_state, .done = window_done, .closed = window_closed,
    .parent = window_parent,
};
static void manager_toplevel(void *data, struct zwlr_foreign_toplevel_manager_v1 *manager,
                             struct zwlr_foreign_toplevel_handle_v1 *handle) {
    struct client_state *s = data; (void)manager;
    struct window_entry *w = calloc(1, sizeof(*w));
    if (!w) {
        fputs("Unable to allocate a window tracking record\n", stderr);
        zwlr_foreign_toplevel_handle_v1_destroy(handle);
        return;
    }
    w->owner = s; w->handle = handle; w->id = ++s->next_id;
    w->next = s->windows;
    s->windows = w;
    if (zwlr_foreign_toplevel_handle_v1_add_listener(handle, &window_listener, w) < 0) {
        s->windows = w->next;
        w->handle = NULL;
        zwlr_foreign_toplevel_handle_v1_destroy(handle);
        free(w);
    }
}
static void manager_finished(void *data, struct zwlr_foreign_toplevel_manager_v1 *manager) {
    struct client_state *s = data; (void)manager;
    s->manager = NULL; s->running = false;
    zwlr_foreign_toplevel_manager_v1_destroy(manager);
}
static const struct zwlr_foreign_toplevel_manager_v1_listener manager_listener = {
    .toplevel = manager_toplevel, .finished = manager_finished,
};
static void output_geometry(void *data, struct wl_output *output, int32_t x, int32_t y, int32_t pw, int32_t ph, int32_t subpixel, const char *make, const char *model, int32_t transform) {(void)data;(void)output;(void)x;(void)y;(void)pw;(void)ph;(void)subpixel;(void)make;(void)model;(void)transform;}
static void output_mode(void *data, struct wl_output *output, uint32_t flags, int32_t width, int32_t height, int32_t refresh) {(void)data;(void)output;(void)flags;(void)width;(void)height;(void)refresh;}
static void output_done(void *data, struct wl_output *output) {(void)data;(void)output;}
static void output_scale(void *data, struct wl_output *output, int32_t factor) {(void)data;(void)output;(void)factor;}
static void output_name(void *data, struct wl_output *output, const char *name) {
    struct client_state *s = data; struct output_entry *o = find_output(s, output);
    if (o && name && *name) { snprintf(o->name, sizeof(o->name), "%s", name); emit_all_windows(s); }
}
static void output_description(void *data, struct wl_output *output, const char *description) {(void)data;(void)output;(void)description;}
static void registry_global(void *data, struct wl_registry *registry, uint32_t name,
                            const char *interface, uint32_t version) {
    struct client_state *s = data;
    if (strcmp(interface, wl_seat_interface.name) == 0 && !s->seat) {
        uint32_t v = version < 5 ? version : 5;
        s->seat = wl_registry_bind(registry, name, &wl_seat_interface, v);
    } else if (strcmp(interface, wl_output_interface.name) == 0) {
        struct output_entry *o = NULL;
        for (size_t i = 0; i < MAX_OUTPUTS; ++i) if (!s->outputs[i].used) { o = &s->outputs[i]; break; }
        if (o) {
            memset(o, 0, sizeof(*o));
            uint32_t v = version < 4 ? version : 4;
            o->proxy = wl_registry_bind(registry, name, &wl_output_interface, v);
            if (o->proxy) {
                o->used = true; o->global_name = name;
                snprintf(o->name, sizeof(o->name), "output-%u", name);
                static const struct wl_output_listener listener = {
                    .geometry = output_geometry, .mode = output_mode, .done = output_done,
                    .scale = output_scale, .name = output_name, .description = output_description,
                };
                wl_output_add_listener(o->proxy, &listener, s);
            }
        }
    } else if (strcmp(interface, zwlr_foreign_toplevel_manager_v1_interface.name) == 0 && !s->manager) {
        uint32_t v = version < 3 ? version : 3;
        s->manager = wl_registry_bind(registry, name,
            &zwlr_foreign_toplevel_manager_v1_interface, v);
        if (s->manager)
            zwlr_foreign_toplevel_manager_v1_add_listener(s->manager, &manager_listener, s);
    }
}
static void registry_remove(void *data, struct wl_registry *registry, uint32_t name) {
    struct client_state *s = data; (void)registry;
    for (size_t i = 0; i < MAX_OUTPUTS; ++i) if (s->outputs[i].used && s->outputs[i].global_name == name) {
        struct wl_output *proxy = s->outputs[i].proxy;
        for (struct window_entry *w = s->windows; w; w = w->next) w->outputs[i] = false;
        s->outputs[i].used = false; s->outputs[i].proxy = NULL;
        if (proxy) wl_output_destroy(proxy);
        emit_all_windows(s); break;
    }
}
static const struct wl_registry_listener registry_listener = {
    .global = registry_global, .global_remove = registry_remove,
};
static void handle_command(struct client_state *s, const char *line) {
    char action[32] = {0};
    unsigned long long requested = 0;
    if (sscanf(line, "%31s %llu", action, &requested) != 2) return;
    for (struct window_entry *w = s->windows; w; w = w->next) {
        if (w->id != (uint64_t)requested || !w->handle) continue;
        if (strcmp(action, "focus") == 0 && s->seat)
            zwlr_foreign_toplevel_handle_v1_activate(w->handle, s->seat);
        else if (strcmp(action, "minimize") == 0)
            zwlr_foreign_toplevel_handle_v1_set_minimized(w->handle);
        else if (strcmp(action, "restore") == 0) {
            zwlr_foreign_toplevel_handle_v1_unset_minimized(w->handle);
            zwlr_foreign_toplevel_handle_v1_unset_maximized(w->handle);
            zwlr_foreign_toplevel_handle_v1_unset_fullscreen(w->handle);
        } else if (strcmp(action, "maximize") == 0)
            zwlr_foreign_toplevel_handle_v1_set_maximized(w->handle);
        else if (strcmp(action, "close") == 0)
            zwlr_foreign_toplevel_handle_v1_close(w->handle);
        else return;
        wl_display_flush(s->display);
        return;
    }
    printf("{\"event\":\"action_error\",\"id\":\"%llu\"}\n", requested);
    fflush(stdout);
}
int main(void) {
    struct client_state s = {0}; s.running = true;
    s.display = wl_display_connect(NULL);
    if (!s.display) { fputs("Wayland connection unavailable\n", stderr); return 2; }
    struct wl_registry *registry = wl_display_get_registry(s.display);
    if (!registry || wl_registry_add_listener(registry, &registry_listener, &s) < 0 ||
        wl_display_roundtrip(s.display) < 0 || !s.manager) {
        fputs("foreign-toplevel protocol unavailable\n", stderr);
        if (registry) wl_registry_destroy(registry);
        wl_display_disconnect(s.display); return 3;
    }
    if (wl_display_roundtrip(s.display) < 0 || wl_display_roundtrip(s.display) < 0) {
        wl_registry_destroy(registry); wl_display_disconnect(s.display); return 3;
    }
    char input[256];
    size_t input_used = 0;
    bool dropping_oversized_line = false;
    while (s.running) {
        wl_display_dispatch_pending(s.display);
        wl_display_flush(s.display);
        struct pollfd fds[2] = {
            {.fd = wl_display_get_fd(s.display), .events = POLLIN},
            {.fd = STDIN_FILENO, .events = POLLIN},
        };
        int result = poll(fds, 2, -1);
        if (result < 0) { if (errno == EINTR) continue; break; }
        if (fds[0].revents & (POLLERR | POLLHUP | POLLNVAL)) break;
        if (fds[0].revents & POLLIN) if (wl_display_dispatch(s.display) < 0) break;
        if (fds[1].revents & POLLIN) {
            char chunk[128];
            ssize_t count = read(STDIN_FILENO, chunk, sizeof(chunk));
            if (count == 0) break;
            if (count < 0) {
                if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
                break;
            }
            for (ssize_t i = 0; i < count; ++i) {
                char ch = chunk[i];
                if (ch == '\n') {
                    if (!dropping_oversized_line) {
                        input[input_used] = '\0';
                        handle_command(&s, input);
                    } else {
                        fputs("Ignoring oversized window command\n", stderr);
                    }
                    input_used = 0;
                    dropping_oversized_line = false;
                } else if (!dropping_oversized_line) {
                    if (input_used + 1 < sizeof(input)) input[input_used++] = ch;
                    else { input_used = 0; dropping_oversized_line = true; }
                }
            }
        }
        if (fds[1].revents & (POLLHUP | POLLERR | POLLNVAL)) break;
    }
    while (s.windows) {
        struct window_entry *w = s.windows;
        s.windows = w->next;
        if (w->handle) zwlr_foreign_toplevel_handle_v1_destroy(w->handle);
        free(w);
    }
    for (size_t i = 0; i < MAX_OUTPUTS; ++i)
        if (s.outputs[i].used && s.outputs[i].proxy) wl_output_destroy(s.outputs[i].proxy);
    if (s.manager) {
        zwlr_foreign_toplevel_manager_v1_stop(s.manager);
        zwlr_foreign_toplevel_manager_v1_destroy(s.manager);
    }
    if (s.seat) wl_seat_destroy(s.seat);
    wl_registry_destroy(registry);
    wl_display_flush(s.display); wl_display_disconnect(s.display);
    return 0;
}
