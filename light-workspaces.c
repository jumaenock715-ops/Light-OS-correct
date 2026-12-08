#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wayland-client.h>
#include "ext-workspace-v1-client-protocol.h"

#define MAX_WORKSPACES 32
#define ACTIVE_STATE 1u

#define MAX_GROUPS 8
#define MAX_OUTPUTS 16
struct output_entry { struct wl_output *handle; char name[128]; };
struct group_entry;
struct workspace_entry {
    struct ext_workspace_handle_v1 *handle;
    char name[64];
    char *id;
    int has_id;
    uint32_t state;
    struct group_entry *group;
};
struct client_state;
struct group_entry {
    struct ext_workspace_group_handle_v1 *handle;
    struct client_state *state;
    struct output_entry *outputs[MAX_OUTPUTS];
    size_t output_count;
};
struct client_state {
    struct wl_display *display;
    struct ext_workspace_manager_v1 *manager;
    struct workspace_entry workspaces[MAX_WORKSPACES];
    struct group_entry groups[MAX_GROUPS];
    struct output_entry outputs[MAX_OUTPUTS];
    size_t count, group_count, output_count;
    int manager_done;
};

static void workspace_id(void *data, struct ext_workspace_handle_v1 *handle,
                         const char *id) {
    struct workspace_entry *entry = data;
    (void)handle;
    if (entry == NULL || id == NULL || id[0] == '\0') {
        return;
    }
    free(entry->id);
    entry->id = strdup(id);
    entry->has_id = entry->id != NULL;
}

static void print_json_string(const char *value) {
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)value; *p; p++) {
        switch (*p) {
        case '"': fputs("\\\"", stdout); break;
        case '\\': fputs("\\\\", stdout); break;
        case '\b': fputs("\\b", stdout); break;
        case '\f': fputs("\\f", stdout); break;
        case '\n': fputs("\\n", stdout); break;
        case '\r': fputs("\\r", stdout); break;
        case '\t': fputs("\\t", stdout); break;
        default:
            if (*p < 0x20) {
                printf("\\u%04x", *p);
            } else {
                putchar(*p);
            }
        }
    }
    putchar('"');
}

static void workspace_name(void *data, struct ext_workspace_handle_v1 *handle,
                           const char *name) {
    struct workspace_entry *entry = data;
    (void)handle;
    snprintf(entry->name, sizeof(entry->name), "%s", name);
}

static void workspace_coordinates(void *data,
        struct ext_workspace_handle_v1 *handle, struct wl_array *coordinates) {
    (void)data; (void)handle; (void)coordinates;
}

static void workspace_state(void *data, struct ext_workspace_handle_v1 *handle,
                             uint32_t state) {
    struct workspace_entry *entry = data;
    (void)handle;
    entry->state = state;
}

static void workspace_capabilities(void *data,
        struct ext_workspace_handle_v1 *handle, uint32_t capabilities) {
    (void)data; (void)handle; (void)capabilities;
}

static void workspace_removed(void *data,
        struct ext_workspace_handle_v1 *handle) {
    struct workspace_entry *entry = data;
    /* The protocol says this proxy is no longer valid after removal. */
    if (entry != NULL && entry->handle == handle) {
        entry->handle = NULL;
        entry->state = 0;
    }
    ext_workspace_handle_v1_destroy(handle);
}

static const struct ext_workspace_handle_v1_listener workspace_listener = {
    .id = workspace_id,
    .name = workspace_name,
    .coordinates = workspace_coordinates,
    .state = workspace_state,
    .capabilities = workspace_capabilities,
    .removed = workspace_removed,
};

static void group_capabilities(void *data,
        struct ext_workspace_group_handle_v1 *group, uint32_t capabilities) {
    (void)data; (void)group; (void)capabilities;
}
static struct output_entry *find_output(struct client_state *s, struct wl_output *o) {
    for (size_t i=0;i<s->output_count;i++) if (s->outputs[i].handle==o) return &s->outputs[i];
    return NULL;
}
static struct workspace_entry *find_workspace(struct client_state *s, struct ext_workspace_handle_v1 *w) {
    for (size_t i=0;i<s->count;i++) if (s->workspaces[i].handle==w) return &s->workspaces[i];
    return NULL;
}
static void group_output_enter(void *data, struct ext_workspace_group_handle_v1 *group, struct wl_output *output) {
    struct group_entry *g=data; (void)group;
    struct output_entry *o=find_output(g->state,output); if (!o) return;
    for(size_t i=0;i<g->output_count;i++) if(g->outputs[i]==o) return;
    if(g->output_count<MAX_OUTPUTS) g->outputs[g->output_count++]=o;
}
static void group_output_leave(void *data, struct ext_workspace_group_handle_v1 *group, struct wl_output *output) {
    struct group_entry *g=data; (void)group;
    struct output_entry *o=find_output(g->state,output);
    for(size_t i=0;i<g->output_count;i++) if(g->outputs[i]==o) {
        for(size_t j=i+1;j<g->output_count;j++) g->outputs[j-1]=g->outputs[j];
        g->output_count--; break;
    }
}
static void group_workspace_enter(void *data, struct ext_workspace_group_handle_v1 *group, struct ext_workspace_handle_v1 *workspace) {
    struct group_entry *g=data; (void)group;
    struct workspace_entry *w=find_workspace(g->state,workspace); if(w) w->group=g;
}
static void group_workspace_leave(void *data, struct ext_workspace_group_handle_v1 *group, struct ext_workspace_handle_v1 *workspace) {
    struct group_entry *g=data; (void)group;
    struct workspace_entry *w=find_workspace(g->state,workspace); if(w && w->group==g) w->group=NULL;
}
static void group_removed(void *data, struct ext_workspace_group_handle_v1 *group) {
    struct group_entry *g=data; if(g && g->handle==group) g->handle=NULL;
    ext_workspace_group_handle_v1_destroy(group);
}
static const struct ext_workspace_group_handle_v1_listener group_listener = {
    .capabilities = group_capabilities,
    .output_enter = group_output_enter,
    .output_leave = group_output_leave,
    .workspace_enter = group_workspace_enter,
    .workspace_leave = group_workspace_leave,
    .removed = group_removed,
};

static void manager_workspace_group(void *data, struct ext_workspace_manager_v1 *manager,
        struct ext_workspace_group_handle_v1 *group) {
    struct client_state *s=data; (void)manager;
    if(s->group_count>=MAX_GROUPS) { ext_workspace_group_handle_v1_destroy(group); return; }
    struct group_entry *g=&s->groups[s->group_count++]; memset(g,0,sizeof(*g));
    g->handle=group; g->state=s;
    ext_workspace_group_handle_v1_add_listener(group,&group_listener,g);
}

static void manager_workspace(void *data,
        struct ext_workspace_manager_v1 *manager,
        struct ext_workspace_handle_v1 *handle) {
    struct client_state *state = data;
    (void)manager;
    if (state->count >= MAX_WORKSPACES) {
        ext_workspace_handle_v1_destroy(handle);
        return;
    }
    struct workspace_entry *entry = &state->workspaces[state->count++];
    memset(entry, 0, sizeof(*entry));
    entry->handle = handle;
    if (ext_workspace_handle_v1_add_listener(handle, &workspace_listener, entry) < 0) {
        state->count--;
        ext_workspace_handle_v1_destroy(handle);
    }
}

static void manager_done(void *data, struct ext_workspace_manager_v1 *manager) {
    struct client_state *state = data;
    (void)manager;
    state->manager_done = 1;
}

static void manager_finished(void *data,
        struct ext_workspace_manager_v1 *manager) {
    struct client_state *state = data;
    (void)manager;
    state->manager_done = 1;
}

static const struct ext_workspace_manager_v1_listener manager_listener = {
    .workspace_group = manager_workspace_group,
    .workspace = manager_workspace,
    .done = manager_done,
    .finished = manager_finished,
};

static const struct wl_output_listener output_listener;

static void registry_global(void *data, struct wl_registry *registry,
        uint32_t name, const char *interface, uint32_t version) {
    struct client_state *state = data;
    if (strcmp(interface, "wl_output") == 0) {
        uint32_t output_version = version < 4 ? version : 4;
        if(state->output_count>=MAX_OUTPUTS) return;
        struct output_entry *o=&state->outputs[state->output_count++]; memset(o,0,sizeof(*o));
        o->handle=wl_registry_bind(registry,name,&wl_output_interface,output_version);
        if(o->handle) wl_output_add_listener(o->handle,&output_listener,o); else state->output_count--;
        return;
    }
    if (strcmp(interface, ext_workspace_manager_v1_interface.name) != 0 ||
        state->manager != NULL) {
        return;
    }
    uint32_t bind_version = version < 1 ? version : 1;
    state->manager = wl_registry_bind(registry, name,
        &ext_workspace_manager_v1_interface, bind_version);
    if (state->manager) {
        ext_workspace_manager_v1_add_listener(state->manager,
            &manager_listener, state);
    }
}

static void registry_remove(void *data, struct wl_registry *registry,
                            uint32_t name) {
    (void)data; (void)registry; (void)name;
}

static void output_geometry(void *data, struct wl_output *output,
        int32_t x, int32_t y, int32_t physical_width, int32_t physical_height,
        int32_t subpixel, const char *make, const char *model, int32_t transform) {
    (void)data; (void)output; (void)x; (void)y; (void)physical_width;
    (void)physical_height; (void)subpixel; (void)make; (void)model; (void)transform;
}
static void output_mode(void *data, struct wl_output *output, uint32_t flags,
        int32_t width, int32_t height, int32_t refresh) {
    (void)data; (void)output; (void)flags; (void)width; (void)height; (void)refresh;
}
static void output_done(void *data, struct wl_output *output) {
    (void)data; (void)output;
}
static void output_scale(void *data, struct wl_output *output, int32_t factor) {
    (void)data; (void)output; (void)factor;
}
static void output_name(void *data, struct wl_output *output, const char *name) {
    struct output_entry *o=data; (void)output;
    if(o && name) snprintf(o->name,sizeof(o->name),"%s",name);
}
static void output_description(void *data, struct wl_output *output,
                               const char *description) {
    (void)data; (void)output; (void)description;
}
static const struct wl_output_listener output_listener = {
    .geometry = output_geometry,
    .mode = output_mode,
    .done = output_done,
    .scale = output_scale,
    .name = output_name,
    .description = output_description,
};

static const struct wl_registry_listener registry_listener = {
    .global = registry_global,
    .global_remove = registry_remove,
};

int main(void) {
    struct client_state state = {0};
    state.display = wl_display_connect(NULL);
    if (!state.display) {
        fputs("workspace-status-unavailable\n", stderr);
        return 3;
    }

    struct wl_registry *registry = wl_display_get_registry(state.display);
    if (!registry || wl_registry_add_listener(registry,
            &registry_listener, &state) < 0 ||
        wl_display_roundtrip(state.display) < 0) {
        wl_display_disconnect(state.display);
        return 3;
    }
    if (!state.manager) {
        puts("0");
        wl_registry_destroy(registry);
        wl_display_disconnect(state.display);
        return 2;
    }

    if (wl_display_roundtrip(state.display) < 0) {
        ext_workspace_manager_v1_destroy(state.manager);
        wl_registry_destroy(registry);
        wl_display_disconnect(state.display);
        return 3;
    }

    int active = 0;
    for (size_t i = 0; i < state.count; i++) {
        if (!(state.workspaces[i].state & ACTIVE_STATE)) {
            continue;
        }
        const char *slot_name = state.workspaces[i].name;
        const char *prefix = "lightos-workspace-";
        if (strncmp(slot_name, prefix, strlen(prefix)) == 0) {
            slot_name += strlen(prefix);
        }
        char *end = NULL;
        errno = 0;
        long index = strtol(slot_name, &end, 10);
        if (!errno && end && *end == '\0' && index >= 1 && index <= 4) {
            active = (int)index;
            break;
        }
    }

    printf("{\"active\":%d,\"groups\":[", active);
    for(size_t i=0;i<state.group_count;i++) {
        if(i) putchar(',');
        fputs("{\"outputs\":[",stdout);
        for(size_t j=0;j<state.groups[i].output_count;j++) {
            if(j) putchar(',');
            print_json_string(state.groups[i].outputs[j]->name);
        }
        fputs("]}",stdout);
    }
    fputs("],\"workspaces\":[",stdout);
    int first = 1;
    for (size_t i = 0; i < state.count; i++) {
        const struct workspace_entry *entry = &state.workspaces[i];
        if (entry->handle == NULL) {
            continue;
        }
        if (!first) {
            putchar(',');
        }
        first = 0;
        fputs("{\"id\":", stdout);
        if (entry->has_id) {
            print_json_string(entry->id);
        } else {
            fputs("null", stdout);
        }
        fputs(",\"name\":", stdout);
        print_json_string(entry->name);
        printf(",\"active\":%s,\"group\":", (entry->state & ACTIVE_STATE) ? "true" : "false");
        if(entry->group) printf("%zu}",(size_t)(entry->group-state.groups)); else fputs("null}",stdout);
    }
    puts("]}");

    for (size_t i = 0; i < state.count; i++) {
        /* A removed event has already destroyed and cleared this proxy. */
        if (state.workspaces[i].handle != NULL) {
            ext_workspace_handle_v1_destroy(state.workspaces[i].handle);
            state.workspaces[i].handle = NULL;
        }
        free(state.workspaces[i].id);
        state.workspaces[i].id = NULL;
    }
    for(size_t i=0;i<state.group_count;i++) if(state.groups[i].handle) ext_workspace_group_handle_v1_destroy(state.groups[i].handle);
    for(size_t i=0;i<state.output_count;i++) if(state.outputs[i].handle) wl_output_destroy(state.outputs[i].handle);
    ext_workspace_manager_v1_stop(state.manager);
    wl_display_roundtrip(state.display);
    ext_workspace_manager_v1_destroy(state.manager);
    wl_registry_destroy(registry);
    wl_display_disconnect(state.display);

    return 0;
}
