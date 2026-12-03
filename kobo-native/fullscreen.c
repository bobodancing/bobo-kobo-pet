/* Browser-free display for the measured Kobo Libra H2O portrait framebuffer. */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "reconnect.h"

int open_boboview_frame(const char *etag, char *request, size_t capacity);
int open_boboview_detail(int slot, const char *revision, const char *etag, char *request, size_t capacity);
int kobo_english(void);
int open_desk_frame(int pet, const char *id, int page, int show_note,
                    const char *etag, char *request, size_t capacity);

enum { WIDTH = 632, HEIGHT = 840, SCREEN_W = WIDTH * 2, SCREEN_H = HEIGHT * 2 };
enum { DEFAULT_PET = 1 }; /* Bobo, the striped mouse. */
enum { FRAME_BYTES = WIDTH / 8 * HEIGHT, ETAG_BYTES = 67, FETCH_INTERVAL = 2500 };
enum { PET_TOP = 124, PET_GROUND = 400, ROAM_BOTTOM = 406, WALK_LIMIT = 120, STRIDE = 24 };
enum { NAV_Y = 26, NAV_HEIGHT = 51, TOOLBAR_BOTTOM = 144 };
enum { ROOM_NAV_TOP = 24, ROOM_NAV_BOTTOM = 96, ROOM_PRESET_X = 464,
       ROOM_STATUS_Y = 104, ROOM_STATUS_HEIGHT = 40, ROOM_DIGITS_Y = 162,
       ROOM_CONTEXT_Y = 244, ROOM_CONTEXT_HEIGHT = 26, ROOM_PROGRESS_Y = 270,
       ROOM_MENU_Y = 318, ROOM_MENU_HEIGHT = 56, ROOM_MENU_X = 48, ROOM_MENU_STEP = 184,
       ROOM_MENU_WIDTH = 168, ROOM_SCENE_Y = 392, ROOM_SCENE_BOTTOM = 696,
       ROOM_ACTION_X = 144, ROOM_ACTION_WIDTH = 344, ROOM_ACTION_Y = 714,
       ROOM_ACTION_HEIGHT = 56, ROOM_WAIT_Y = 788 };
/* Source coordinates in the bilingual room-ui atlas. */
enum { ROOM_ATLAS_ACTION_X = 288, ROOM_ATLAS_NAV_X = 320, ROOM_ATLAS_NAV_Y = 400,
       ROOM_ATLAS_WAIT_X = 456, ROOM_ATLAS_WAIT_Y = 456, ROOM_ATLAS_UNIT_X = 336,
       ROOM_ATLAS_CONTEXT_Y = 448, ROOM_ATLAS_MENU_Y = 648, ROOM_ATLAS_DIGITS_Y = 760 };
/* Match the byte-aligned scene crop in kobo_room_motion.py. */
enum { ROOM_MOTION_X = 88, ROOM_MOTION_Y = 400, ROOM_MOTION_WIDTH = 536,
       ROOM_MOTION_HEIGHT = 248, ROOM_MOTION_FRAMES = 10, ROOM_MOTION_MS = 260,
       FOCUS_OPEN_FRAMES = 12, ROOM_ATLAS_MAX_FRAMES = 14, ROOM_REMINDER_MS = 25000,
       ROOM_MOTION_ROW = ROOM_MOTION_WIDTH / 8,
       ROOM_MOTION_FRAME_BYTES = ROOM_MOTION_ROW * ROOM_MOTION_HEIGHT,
       ROOM_MOTION_BYTES = ROOM_MOTION_FRAME_BYTES * ROOM_ATLAS_MAX_FRAMES };
enum { MARKET_FOOTER_Y = 800, MARKET_OFFLINE_X = 320, MARKET_INTERVAL = 60000,
       MARKET_DETAIL_WAIT = 1800, MARKET_DETAIL_RETRY = 8000 };
/* Match the small atlas generated in boboview.py. The status text starts to its right. */
enum { MARKET_WALK_LEFT = 24, MARKET_WALK_WIDTH = 48, MARKET_WALK_HEIGHT = 36,
       MARKET_WALK_FRAMES = 6, MARKET_WALK_STRIDE = 8, MARKET_WALK_STEPS = 6,
       MARKET_WALK_STEP_MS = 300, MARKET_WALK_PAUSE_MS = 2000, MARKET_WALK_FIRST_MS = 1800,
       MARKET_WALK_FRAME_BYTES = MARKET_WALK_WIDTH / 8 * MARKET_WALK_HEIGHT,
       MARKET_WALK_BYTES = MARKET_WALK_FRAME_BYTES * MARKET_WALK_FRAMES };
/* Keep the tall reply bounds in sync with the Windows inline=2 renderer. */
enum { REPLY_LEFT = 48, REPLY_RIGHT = 584, REPLY_BOTTOM = 785, REPLY_RAIL_X = 552,
       REPLY_RAIL_BOTTOM = REPLY_BOTTOM - 22, SWIPE_MIN = 26, TAP_SLOP = 12 };
/* Match the toggle drawn by Windows, with extra room around the icon for touch. */
enum { NOTE_HIT_LEFT = 519, NOTE_HIT_RIGHT = 589, NOTE_HIT_TOP = 468, NOTE_HIT_BOTTOM = 525,
       NOTE_BOX_TOP = 480, NOTE_BOX_BOTTOM = 788, NOTE_FOOTER_TOP = 808 };
enum note_view { NO_NOTE, NOTE_AVAILABLE, NOTE_VISIBLE };
enum { USAGE_LEFT = 160, USAGE_TOP = 480, USAGE_RIGHT = 568, USAGE_BOTTOM = 518 };
struct reply_page {char id[17]; int page, count, top; enum note_view note;};
enum pose { OTHER_POSE, IDLE_POSE, WORK_POSE, ATTENTION_POSE, FAILED_POSE, DONE_POSE };
enum motion { NO_MOTION, BLINK, NOD, JUMP };
enum action { WALK, IDLE_BLINK, EAR_TWITCH };
enum phase { STILL, RESTORE, WALK_STEP, LOOK_AROUND, INVESTIGATE, SETTLE, PET_NOD, WORK_INTRO };
struct movement {
    int x, mirror, direction, steps, foot, pace, investigate, work_step;
    enum phase phase;
    int64_t deadline;
};
enum bobo_clip { BOBO_NONE, BOBO_ROAM, BOBO_TAP, BOBO_WORK, BOBO_WAIT, BOBO_DONE,
                 BOBO_EAR, BOBO_KEY, BOBO_GLANCE, BOBO_REST, BOBO_SEARCH };
enum { BOBO_FRAMES = 10, BOBO_W = 208, BOBO_H = 184, BOBO_TOP = 128, BOBO_TRAVEL = 56,
       RECENT_COMPLETIONS = 256 };
struct bobo_box {int left, top, right, bottom;};
struct bobo_motion {
    enum bobo_clip clip, cached_clip;
    int index, direction, tap_left, hide_calculator;
    int64_t deadline;
    struct bobo_box previous;
    uint8_t atlas[FRAME_BYTES];
};
static const char pbm_header[] = "P4\n632 840\n";
static const char *const sample[] = {"idle", "working", "waiting_approval", "done"};
static volatile sig_atomic_t stopping;

enum panel { CLOSED, ROOM, MARKET, MARKET_DETAIL };
enum reconnect_notice { RECONNECT_HIDDEN, RECONNECT_SEARCHING, RECONNECT_OFFLINE };
enum { RECONNECT_NOTICE_MS = 8000, RECONNECT_LEFT = 40, RECONNECT_TOP = 472,
       RECONNECT_RIGHT = 584, RECONNECT_BOTTOM = 784 };
enum timer_stage { TIMER_OFF, FOCUS, BREAK, FOCUS_DONE, BREAK_DONE };
enum preset { CLASSIC, SHORT, LONG, PRESET_COUNT };
enum control { NONE, EXIT, SHOW_TIMER, SHOW_MARKET, CLOSE_PANEL,
               START_FOCUS, START_BREAK, PAUSE_TIMER, RESUME_TIMER, END_TIMER,
               TOGGLE_PRESETS, CHOOSE_SHORT, CHOOSE_CLASSIC, CHOOSE_LONG, DISMISS_PRESETS,
               PET_TAP, REPLY_PREVIOUS, REPLY_NEXT, TOGGLE_NOTE,
               MARKET_CARD_FIRST, MARKET_CARD_LAST=MARKET_CARD_FIRST+5,
               NETWORK_RETRY, FIRST_DEMO };
enum { MINUTE = 60000, FOCUS_MINUTES = 25, BREAK_MINUTES = 5,
       CYCLE_ROUNDS = 4, LONG_BREAK_MINUTES = 15 };
static const struct { int focus, rest; } presets[PRESET_COUNT] = {
    [CLASSIC] = {FOCUS_MINUTES, BREAK_MINUTES}, [SHORT] = {15, 3}, [LONG] = {50, 10},
};

struct pomodoro {
    enum timer_stage stage;
    int64_t deadline, paused_ms;
    enum preset preset;
    int round, choosing;
    int64_t reminder;
};

struct toolbar_view {
    enum panel panel;
    enum timer_stage stage;
    int paused;
    int minutes;
    enum preset preset;
    int round, choosing;
    int market_count;
    enum reconnect_notice notice;
};

enum room_scene { ROOM_READY, ROOM_APPROACH, ROOM_OPENING, ROOM_STUDY,
                  ROOM_CLOSING, ROOM_CLOSED, ROOM_STRETCH, ROOM_REST,
                  ROOM_BOBO_FINISH, ROOM_BOBO_BREAK, ROOM_BOBO_FOCUS, ROOM_BOBO_WAKE };

struct room_motion {
    enum room_scene scene;
    int frame;
    int64_t deadline;
};

struct room_motion_atlas {
    enum room_scene scene;
    uint8_t bits[ROOM_MOTION_BYTES];
};

struct market {
    int fd, loaded, offline, reconnect;
    int64_t next, due;
    size_t sent, used;
    char etag[ETAG_BYTES], request[512];
    int count, pending;
    char revision[65];
    char reply[FRAME_BYTES + 2048];
    uint8_t bits[FRAME_BYTES];
};

struct market_walk {
    int x, direction, frame, steps;
    int64_t next;
    uint8_t atlas[MARKET_WALK_BYTES];
};

static const char *const room_assets[][ROOM_REST + 1] = {
    {"room-ready", "room-approach", "room-opening", "room-study",
     "room-closing", "room-closed", "room-stretch", "room-rest"},
    {"room-bobo-ready", "room-bobo-approach", "room-bobo-opening", "room-bobo-study",
     "room-bobo-closing", "room-bobo-closed", "room-bobo-stretch", "room-bobo-rest"},
};

static void timer_tick(struct pomodoro *timer, int64_t now)
{
    if (timer->deadline && now >= timer->deadline) {
        timer->stage = timer->stage == FOCUS ? FOCUS_DONE : BREAK_DONE;
        timer->reminder = timer->deadline + ROOM_REMINDER_MS;
        timer->deadline = 0;
    }
}

static void timer_action(struct pomodoro *timer, enum control control, int64_t now)
{
    if (control == START_FOCUS && (timer->stage == TIMER_OFF || timer->stage == BREAK_DONE)) {
        timer->reminder = 0;
        if (timer->stage == BREAK_DONE)
            timer->round = (timer->round + 1) % CYCLE_ROUNDS;
        timer->stage = FOCUS;
        timer->deadline = now + presets[timer->preset].focus * MINUTE;
        timer->choosing = 0;
    } else if (control == START_BREAK && timer->stage == FOCUS_DONE) {
        timer->reminder = 0;
        int minutes = timer->round == CYCLE_ROUNDS - 1 ? LONG_BREAK_MINUTES : presets[timer->preset].rest;
        timer->stage = BREAK;
        timer->deadline = now + minutes * MINUTE;
    } else if (control == PAUSE_TIMER && timer->deadline) {
        timer->paused_ms = timer->deadline - now;
        timer->deadline = 0;
    } else if (control == RESUME_TIMER && timer->paused_ms) {
        timer->deadline = now + timer->paused_ms;
        timer->paused_ms = 0;
    } else if (control == END_TIMER && (timer->stage == FOCUS || timer->stage == BREAK)) {
        if (timer->stage == BREAK)
            timer->round = (timer->round + 1) % CYCLE_ROUNDS;
        timer->stage = TIMER_OFF;
        timer->deadline = timer->paused_ms = 0;
    } else if (timer->stage == TIMER_OFF) {
        switch (control) {
        case TOGGLE_PRESETS: timer->choosing = !timer->choosing; break;
        case CHOOSE_SHORT: timer->preset = SHORT; timer->choosing = 0; break;
        case CHOOSE_CLASSIC: timer->preset = CLASSIC; timer->choosing = 0; break;
        case CHOOSE_LONG: timer->preset = LONG; timer->choosing = 0; break;
        case DISMISS_PRESETS: timer->choosing = 0; break;
        default: break;
        }
    }
}

static struct toolbar_view toolbar_view(enum panel panel, const struct pomodoro *timer, int64_t now)
{
    int64_t remaining = timer->deadline ? timer->deadline - now : timer->paused_ms;
    return (struct toolbar_view){
        .panel = panel, .stage = timer->stage, .paused = timer->paused_ms > 0,
        .minutes = remaining > 0 ? (int)((remaining + MINUTE - 1) / MINUTE) : 0,
        .preset = timer->preset, .round = timer->round, .choosing = timer->choosing,
    };
}

static int64_t timer_wake(const struct pomodoro *timer, int64_t now)
{
    if (!timer->deadline)
        return -1;
    if (timer->deadline <= now)
        return now;
    int minutes = toolbar_view(CLOSED, timer, now).minutes;
    return timer->deadline - (minutes - 1) * MINUTE;
}

static int room_strip(struct toolbar_view view)
{
    int long_break = view.round == CYCLE_ROUNDS - 1;
    switch (view.stage) {
    case TIMER_OFF: return 0;
    case FOCUS: return view.paused ? 2 : 1;
    case FOCUS_DONE: return long_break ? 7 : 3;
    case BREAK: return (long_break ? 8 : 4) + view.paused;
    case BREAK_DONE: return long_break ? 10 : 6;
    }
    return 0;
}

static int room_action_tile(struct toolbar_view view)
{
    switch (view.stage) {
    case TIMER_OFF: return 0;
    case FOCUS: case BREAK: return view.paused ? 2 : 1;
    case FOCUS_DONE: return view.round == CYCLE_ROUNDS - 1 ? 4 : 3;
    case BREAK_DONE: return view.round == CYCLE_ROUNDS - 1 ? 6 : 5;
    }
    return 0;
}

static int room_progress(struct toolbar_view view)
{
    switch (view.stage) {
    case TIMER_OFF: return 0;
    case FOCUS: {
        int duration = presets[view.preset].focus;
        return (duration - view.minutes) * 5 / duration;
    }
    case FOCUS_DONE:
    case BREAK:
    case BREAK_DONE: return 5;
    }
    return 0;
}

static enum panel toolbar_control(enum panel panel, struct pomodoro *timer, enum control control,
                                  int64_t now)
{
    timer_tick(timer, now);
    if (panel == MARKET && control >= MARKET_CARD_FIRST && control <= MARKET_CARD_LAST)
        return MARKET_DETAIL;
    switch (control) {
    case SHOW_TIMER: return ROOM;
    case SHOW_MARKET: return MARKET;
    case CLOSE_PANEL: timer->choosing = 0; return panel == MARKET_DETAIL ? MARKET : CLOSED;
    case START_FOCUS:
    case START_BREAK:
    case PAUSE_TIMER:
    case RESUME_TIMER:
    case END_TIMER:
    case TOGGLE_PRESETS:
    case CHOOSE_SHORT:
    case CHOOSE_CLASSIC:
    case CHOOSE_LONG:
    case DISMISS_PRESETS: timer_action(timer, control, now); break;
    default: break;
    }
    return panel;
}

static int room_has_motion_frames(enum room_scene scene)
{
    return scene >= ROOM_BOBO_FINISH;
}

static int room_done(enum timer_stage stage)
{
    return stage == FOCUS_DONE || stage == BREAK_DONE;
}

static struct room_motion steady_room_motion(int pet, enum timer_stage stage)
{
    static const enum room_scene scenes[] = {ROOM_READY, ROOM_STUDY, ROOM_REST,
                                             ROOM_CLOSED, ROOM_REST};
    if (pet && stage == FOCUS)
        return (struct room_motion){.scene = ROOM_BOBO_FOCUS, .frame = FOCUS_OPEN_FRAMES - 1};
    if (pet && stage == FOCUS_DONE)
        return (struct room_motion){.scene = ROOM_BOBO_FINISH, .frame = ROOM_MOTION_FRAMES - 1};
    if (pet && stage == BREAK_DONE)
        return (struct room_motion){.scene = ROOM_BOBO_WAKE, .frame = ROOM_MOTION_FRAMES - 1};
    if (pet && stage == BREAK)
        return (struct room_motion){.scene = ROOM_BOBO_BREAK, .frame = ROOM_MOTION_FRAMES - 1};
    return (struct room_motion){.scene = scenes[stage]};
}

static struct room_motion next_room_motion(int pet, struct room_motion room, struct toolbar_view old,
                                           struct toolbar_view view, int64_t now)
{
    if (old.panel != ROOM)
        return steady_room_motion(pet, view.stage);
    if (old.stage != view.stage) {
        switch (view.stage) {
        case FOCUS: return (struct room_motion){.scene = pet ? ROOM_BOBO_FOCUS : ROOM_APPROACH};
        case FOCUS_DONE: return (struct room_motion){.scene = pet ? ROOM_BOBO_FINISH : ROOM_CLOSING};
        case BREAK: return (struct room_motion){.scene = pet ? ROOM_BOBO_BREAK : ROOM_STRETCH};
        case BREAK_DONE: return (struct room_motion){.scene = pet ? ROOM_BOBO_WAKE : ROOM_REST};
        default: return steady_room_motion(pet, view.stage);
        }
    }
    if (old.paused != view.paused)
        return steady_room_motion(pet, view.stage);
    if (!room.deadline || now < room.deadline)
        return room;
    if (room_has_motion_frames(room.scene)) {
        int frame = room.frame + 1;
        if (room.scene == ROOM_BOBO_FOCUS && frame == ROOM_ATLAS_MAX_FRAMES)
            frame = FOCUS_OPEN_FRAMES - 1;
        if (room.scene == ROOM_BOBO_BREAK && frame == ROOM_MOTION_FRAMES + 2)
            frame = ROOM_MOTION_FRAMES - 1;
        if ((room.scene == ROOM_BOBO_FINISH || room.scene == ROOM_BOBO_WAKE) &&
            frame == ROOM_MOTION_FRAMES + 2)
            frame = ROOM_MOTION_FRAMES - 1;
        return (struct room_motion){.scene = room.scene, .frame = frame};
    }
    if (room.scene == ROOM_APPROACH)
        return (struct room_motion){.scene = ROOM_OPENING};
    return steady_room_motion(pet, view.stage);
}

static int room_scene_duration(struct room_motion room, struct toolbar_view view, int64_t now)
{
    if (view.paused)
        return 0;
    static const int opening[] = {220, 230, 230, 240, 250, 250, 240, 260, 400, 280, 260};
    switch (room.scene) {
    case ROOM_APPROACH: return 450;
    case ROOM_OPENING:
    case ROOM_CLOSING:
    case ROOM_STRETCH: return 600;
    case ROOM_BOBO_FOCUS:
        if (room.frame < FOCUS_OPEN_FRAMES - 1)
            return opening[room.frame];
        return room.frame == FOCUS_OPEN_FRAMES - 1 ? 5000 + now % 2001 : 260;
    case ROOM_BOBO_BREAK:
        if (view.stage != BREAK)
            return 0;
        return room.frame == ROOM_MOTION_FRAMES - 1 ? 5000 + now % 3001 : ROOM_MOTION_MS;
    case ROOM_BOBO_FINISH: case ROOM_BOBO_WAKE:
        return room.frame == ROOM_MOTION_FRAMES - 1 ? 0 : ROOM_MOTION_MS;
    default: return 0;
    }
}

struct rect {
    uint32_t top, left, width, height;
};

/* Linux i.MX6SLL EPDC v2 userspace ABI, as used by the Kobo Mark 7 kernel. */
struct epdc_update {
    struct rect region;
    uint32_t waveform, mode, marker;
    int32_t temperature;
    uint32_t flags;
    int32_t dither, quantization;
    struct {
        uint32_t address, width, height;
        struct rect region;
    } alternate;
};
_Static_assert(sizeof(struct epdc_update) == 72, "EPDC v2 structure size");

struct epdc_wait {
    uint32_t marker, collision;
};

struct screen {
    int fd;
    struct fb_fix_screeninfo fixed;
    struct fb_var_screeninfo var;
    uint8_t *map;
};

static void stop(int signal_number)
{
    (void)signal_number;
    stopping = 1;
}

static int64_t milliseconds(void)
{
    struct timespec time;
    clock_gettime(CLOCK_MONOTONIC, &time);
    return (int64_t)time.tv_sec * 1000 + time.tv_nsec / 1000000;
}

static int open_screen(struct screen *screen)
{
    screen->fd = open("/dev/fb0", O_RDWR | O_CLOEXEC);
    struct fb_fix_screeninfo *f = &screen->fixed;
    struct fb_var_screeninfo *v = &screen->var;
    if (screen->fd < 0 || ioctl(screen->fd, FBIOGET_FSCREENINFO, f) < 0 ||
        ioctl(screen->fd, FBIOGET_VSCREENINFO, v) < 0)
        return -1;
    if (strncmp(f->id, "mxc_epdc_fb", sizeof f->id) || f->type != FB_TYPE_PACKED_PIXELS ||
        f->visual != FB_VISUAL_TRUECOLOR ||
        v->xres != SCREEN_W || v->yres != SCREEN_H || v->xoffset || v->yoffset ||
        v->bits_per_pixel != 32 || (v->rotate != 0 && v->rotate != 2) ||
        v->red.offset != 16 || v->green.offset != 8 || v->blue.offset != 0 ||
        v->red.length != 8 || v->green.length != 8 || v->blue.length != 8 ||
        f->line_length < SCREEN_W * 4 || f->line_length % 4 ||
        f->smem_len / SCREEN_H < f->line_length) {
        errno = ENOTSUP;
        return -1;
    }
    screen->map = mmap(NULL, f->smem_len, PROT_READ | PROT_WRITE, MAP_SHARED, screen->fd, 0);
    return screen->map == MAP_FAILED ? -1 : 0;
}

static int open_touch(void)
{
    for (int i = 0; i < 16; ++i) {
        char path[32], name[40] = {0};
        struct input_absinfo x, y;
        snprintf(path, sizeof path, "/dev/input/event%d", i);
        int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0)
            continue;
        if (ioctl(fd, EVIOCGNAME(sizeof name - 1), name) >= 0 && !strcmp(name, "cyttsp5_mt") &&
            ioctl(fd, EVIOCGABS(ABS_MT_POSITION_X), &x) >= 0 &&
            ioctl(fd, EVIOCGABS(ABS_MT_POSITION_Y), &y) >= 0 &&
            x.minimum == 0 && x.maximum == SCREEN_H - 1 &&
            y.minimum == 0 && y.maximum == SCREEN_W - 1)
            return fd;
        close(fd);
    }
    errno = ENODEV;
    return -1;
}

static int refresh_region(const struct screen *screen, int full, unsigned left, unsigned top,
                          unsigned right, unsigned bottom)
{
    static unsigned sequence;
    struct epdc_update update = {
        .region = {.top = top * 2, .left = left * 2,
                   .width = (right - left) * 2, .height = (bottom - top) * 2},
        .waveform = full ? 2 : 257, /* GC16 for hand-off, AUTO for content changes. */
        .mode = full ? 1 : 0,
        .marker = ((uint32_t)getpid() << 16) | (++sequence & 0xffff),
        .temperature = 0x1000,
    };
    struct epdc_wait wait = {.marker = update.marker};
    if (ioctl(screen->fd, _IOW('F', 0x2e, struct epdc_update), &update) < 0)
        return -1;
    if (ioctl(screen->fd, _IOWR('F', 0x2f, struct epdc_wait), &wait) < 0) {
        /* Libra H2O can time out waiting even after accepting an update. */
        if (errno != ETIMEDOUT && errno != ETIME && errno != EINTR)
            return -1;
        perror("Fullscreen update completion");
    }
    return 0;
}

static void paint_rows(const struct screen *screen, const uint8_t *row,
                       unsigned left, unsigned top, unsigned right, unsigned bottom)
{
    for (size_t y = top; y < bottom; ++y, row += WIDTH / 8) {
        uint32_t *first = (void *)(screen->map + y * 2 * screen->fixed.line_length);
        uint32_t *second = (void *)((uint8_t *)first + screen->fixed.line_length);
        for (size_t x = left; x < right; ++x) {
            uint8_t byte = row[x / 8];
            uint32_t color = byte & (0x80u >> (x % 8)) ? 0xff000000 : 0xffffffff;
            first[2 * x] = first[2 * x + 1] = second[2 * x] = second[2 * x + 1] = color;
        }
    }
}

static void paint_region(const struct screen *screen, const uint8_t *bits,
                         unsigned left, unsigned top, unsigned right, unsigned bottom)
{
    paint_rows(screen, bits + top * (WIDTH / 8), left, top, right, bottom);
}

static int refresh(const struct screen *screen, int full)
{
    return refresh_region(screen, full, 0, 0, WIDTH, HEIGHT);
}

static void copy_tile(uint8_t *target, const uint8_t *atlas, int x, int y,
                      int src_x, int src_y, int width, int height)
{
    for (int row = 0; row < height; ++row)
        memcpy(target + (y + row) * (WIDTH / 8) + x / 8,
               atlas + (src_y + row) * (WIDTH / 8) + src_x / 8, width / 8);
}

static int has_english_asset(const char *name)
{
    static const char *desk_text[] = {
        "striped-mouse-idle", "striped-mouse-working", "striped-mouse-waiting_approval",
        "striped-mouse-done", "striped-mouse-offline"
    };
    if (strcmp(name, "room-ui") == 0 || strcmp(name, "desk-searching") == 0 ||
        strcmp(name, "desk-disconnected") == 0 ||
        strncmp(name, "room-bobo-", 10) == 0 ||
        strncmp(name, "boboview-", 9) == 0)
        return strcmp(name, "room-bobo-finish") != 0 && strcmp(name, "room-bobo-break") != 0 &&
               strcmp(name, "room-bobo-wake") != 0 &&
               strcmp(name, "boboview-walk") != 0;
    for (size_t i = 0; i < sizeof desk_text / sizeof *desk_text; ++i)
        if (strcmp(name, desk_text[i]) == 0)
            return 1;
    return 0;
}

static int read_pbm(const char *directory, const char *name, uint8_t *bits);

static int read_room_motion(const char *directory, const char *name, int frames, uint8_t *bits);
static int read_market_walk(const char *directory, uint8_t *bits);

static int market_region(const struct screen *screen, const uint8_t *old, const uint8_t *bits,
                         int left, int top, int right, int bottom)
{
    for (int y = top; y < bottom; ++y) {
        int start = y * (WIDTH / 8) + left / 8;
        if (memcmp(old + start, bits + start, (right - left) / 8)) {
            paint_region(screen, bits, left, top, right, bottom);
            return refresh_region(screen, 0, left, top, right, bottom);
        }
    }
    return 0;
}

static int paint_reply(const struct screen *screen, uint8_t *old, const uint8_t *frame, int top)
{
    int result = market_region(screen, old, frame, REPLY_LEFT, top, REPLY_RIGHT, REPLY_BOTTOM);
    if (result >= 0)
        copy_tile(old, frame, REPLY_LEFT, top, REPLY_LEFT, top,
                  REPLY_RIGHT - REPLY_LEFT, REPLY_BOTTOM - top);
    return result;
}

static int paint_note_view(const struct screen *screen, const uint8_t *old, const uint8_t *frame)
{
    if (market_region(screen, old, frame, REPLY_LEFT, NOTE_BOX_TOP, REPLY_RIGHT, NOTE_BOX_BOTTOM) < 0)
        return -1;
    return market_region(screen, old, frame, 32, NOTE_FOOTER_TOP, 600, HEIGHT);
}

static int paint_usage_only(const struct screen *screen, const uint8_t *old, const uint8_t *frame)
{
    enum { ROW = WIDTH / 8 };
    if (memcmp(old, frame, USAGE_TOP * ROW) ||
        memcmp(old + USAGE_BOTTOM * ROW, frame + USAGE_BOTTOM * ROW, (HEIGHT - USAGE_BOTTOM) * ROW))
        return 0;
    for (int y = USAGE_TOP; y < USAGE_BOTTOM; ++y) {
        int row = y * ROW;
        if (memcmp(old + row, frame + row, USAGE_LEFT / 8) ||
            memcmp(old + row + USAGE_RIGHT / 8, frame + row + USAGE_RIGHT / 8,
                   (WIDTH - USAGE_RIGHT) / 8))
            return 0;
    }
    return market_region(screen, old, frame, USAGE_LEFT, USAGE_TOP, USAGE_RIGHT, USAGE_BOTTOM) < 0 ? -1 : 1;
}

static int paint_market_walk(const struct screen *screen, const struct market_walk *walk,
                             int previous, int initial)
{
    enum { ROW = WIDTH / 8, SPRITE_ROW = MARKET_WALK_WIDTH / 8 };
    uint8_t rows[MARKET_WALK_HEIGHT * ROW] = {0};
    const uint8_t *sprite = walk->atlas + walk->frame * MARKET_WALK_FRAME_BYTES;
    for (int y = 0; y < MARKET_WALK_HEIGHT; ++y) {
        for (int column = 0; column < MARKET_WALK_WIDTH; ++column) {
            int source_x = walk->direction > 0 ? MARKET_WALK_WIDTH - 1 - column : column;
            if (sprite[y * SPRITE_ROW + source_x / 8] & (0x80u >> (source_x % 8))) {
                int x = walk->x + column;
                rows[y * ROW + x / 8] |= 0x80u >> (x % 8);
            }
        }
    }
    int left = previous < walk->x ? previous : walk->x;
    int right = (previous > walk->x ? previous : walk->x) + MARKET_WALK_WIDTH;
    int bottom = MARKET_FOOTER_Y + MARKET_WALK_HEIGHT;
    paint_rows(screen, rows, left, MARKET_FOOTER_Y, right, bottom);
    return initial ? 0 : refresh_region(screen, 0, left, MARKET_FOOTER_Y, right, bottom);
}

static int advance_market_walk(const struct screen *screen, struct market_walk *walk, int64_t now)
{
    if (!walk->next || now < walk->next)
        return 0;
    if (!walk->frame) {
        if (walk->x == MARKET_WALK_LEFT)
            walk->direction = 1;
        else if (walk->x + MARKET_WALK_WIDTH == MARKET_OFFLINE_X)
            walk->direction = -1;
        walk->steps = MARKET_WALK_STEPS;
    }
    int previous = walk->x;
    int x = previous + walk->direction * MARKET_WALK_STRIDE;
    if (!walk->steps || x < MARKET_WALK_LEFT || x + MARKET_WALK_WIDTH > MARKET_OFFLINE_X) {
        walk->frame = 0;
        walk->next = now + MARKET_WALK_PAUSE_MS;
    } else {
        walk->x = x;
        walk->frame = walk->frame % (MARKET_WALK_FRAMES - 1) + 1;
        --walk->steps;
        walk->next = now + MARKET_WALK_STEP_MS;
    }
    return paint_market_walk(screen, walk, previous, 0);
}

static int paint_market(const struct screen *screen, struct market *market,
                        const uint8_t *snapshot, const uint8_t *offline, int disconnected,
                        int walking)
{
    int footer_left = walking ? MARKET_OFFLINE_X : 0;
    if (snapshot) {
        if (market_region(screen, market->bits, snapshot, 0, 0, WIDTH, 112) < 0)
            return -1;
        for (int index = 0; index < 6; ++index) {
            int x = 24 + index % 2 * 304, y = 120 + index / 2 * 228;
            if (market_region(screen, market->bits, snapshot, x, y, x + 280, y + 210) < 0)
                return -1;
        }
        if (!market->offline &&
            market_region(screen, market->bits, snapshot, footer_left, MARKET_FOOTER_Y, WIDTH, HEIGHT) < 0)
            return -1;
        if (market->offline && !walking)
            paint_region(screen, snapshot, 0, MARKET_FOOTER_Y, MARKET_OFFLINE_X, HEIGHT);
        memcpy(market->bits, snapshot, FRAME_BYTES);
    }
    if (market->offline != disconnected) {
        int left = snapshot ? footer_left : MARKET_OFFLINE_X;
        paint_region(screen, disconnected ? offline : market->bits, MARKET_OFFLINE_X,
                     MARKET_FOOTER_Y, WIDTH, HEIGHT);
        if (refresh_region(screen, 0, left, MARKET_FOOTER_Y, WIDTH, HEIGHT) < 0)
            return -1;
    }
    market->offline = disconnected;
    return 0;
}

static int paint_detail(const struct screen *screen, struct market *detail, const uint8_t *frame,
                        const uint8_t *offline, int disconnected)
{
    if (frame) {
        if (market_region(screen, detail->bits, frame, 0, 112, WIDTH, 320) < 0 ||
            market_region(screen, detail->bits, frame, 0, 320, WIDTH, 712) < 0 ||
            market_region(screen, detail->bits, frame, 0, 712, WIDTH, MARKET_FOOTER_Y) < 0 ||
            (!detail->offline && market_region(screen, detail->bits, frame, 0, MARKET_FOOTER_Y, WIDTH, HEIGHT) < 0))
            return -1;
        memcpy(detail->bits, frame, FRAME_BYTES);
        detail->loaded = 1;
    }
    if (detail->offline != disconnected) {
        if (disconnected && !detail->loaded &&
            market_region(screen, detail->bits, offline, 0, 112, WIDTH, MARKET_FOOTER_Y) < 0)
            return -1;
        paint_region(screen, disconnected ? offline : detail->bits, MARKET_OFFLINE_X, MARKET_FOOTER_Y, WIDTH, HEIGHT);
        if (refresh_region(screen, 0, MARKET_OFFLINE_X, MARKET_FOOTER_Y, WIDTH, HEIGHT) < 0)
            return -1;
        if (disconnected && !detail->loaded)
            memcpy(detail->bits, offline, FRAME_BYTES);
    }
    detail->offline = disconnected;
    return 0;
}

static void fill_tile(uint8_t *layer, int x, int y, int width, int height, int color)
{
    for (int row = y; row < y + height; ++row)
        memset(layer + row * (WIDTH / 8) + x / 8, color, width / 8);
}

static int room_minutes(struct toolbar_view view)
{
    return view.stage == TIMER_OFF ? presets[view.preset].focus : view.minutes;
}

static int update_room_region(const struct screen *screen, const uint8_t *bits, int initial,
                              int left, int top, int right, int bottom)
{
    if (initial)
        return 0;
    paint_region(screen, bits, left, top, right, bottom);
    return refresh_region(screen, 0, left, top, right, bottom);
}

static int paint_room_motion(const struct screen *screen, const char *directory,
                             struct room_motion_atlas *motion_atlas, uint8_t *layer,
                             struct room_motion motion, int initial)
{
    if (motion_atlas->scene != motion.scene) {
        const char *name = motion.scene == ROOM_BOBO_FINISH ? "room-bobo-finish" :
                           motion.scene == ROOM_BOBO_WAKE ? "room-bobo-wake" :
                           motion.scene == ROOM_BOBO_BREAK ? "room-bobo-break" : "room-bobo-focus";
        int frames = motion.scene == ROOM_BOBO_FOCUS ? ROOM_ATLAS_MAX_FRAMES : ROOM_MOTION_FRAMES + 2;
        if (read_room_motion(directory, name, frames, motion_atlas->bits) < 0)
            return -1;
        motion_atlas->scene = motion.scene;
    }
    const uint8_t *frame = motion_atlas->bits + motion.frame * ROOM_MOTION_FRAME_BYTES;
    int left = ROOM_MOTION_ROW, right = 0, top = ROOM_MOTION_HEIGHT, bottom = 0;
    for (int y = 0; y < ROOM_MOTION_HEIGHT; ++y) {
        uint8_t *row = layer + (ROOM_MOTION_Y + y) * (WIDTH / 8) + ROOM_MOTION_X / 8;
        for (int byte = 0; byte < ROOM_MOTION_ROW; ++byte) {
            uint8_t value = frame[y * ROOM_MOTION_ROW + byte];
            if (row[byte] == value)
                continue;
            row[byte] = value;
            if (byte < left)
                left = byte;
            if (byte >= right)
                right = byte + 1;
            if (y < top)
                top = y;
            bottom = y + 1;
        }
    }
    if (!right)
        return 0;
    return update_room_region(screen, layer, initial, ROOM_MOTION_X + left * 8, ROOM_MOTION_Y + top,
                              ROOM_MOTION_X + right * 8, ROOM_MOTION_Y + bottom);
}

static int paint_room(const struct screen *screen, const char *directory, const uint8_t *atlas,
                      uint8_t *layer, int pet, struct room_motion_atlas *motion_atlas,
                      struct room_motion motion, int scene_changed,
                      struct toolbar_view old, struct toolbar_view view,
                      int old_wait, int wait)
{
    int initial = old.panel != ROOM;
    if (scene_changed && room_has_motion_frames(motion.scene)) {
        if (initial && read_pbm(directory, room_assets[pet][ROOM_STUDY], layer) < 0)
            return -1;
        if (paint_room_motion(screen, directory, motion_atlas, layer, motion, initial) < 0)
            return -1;
    } else if (scene_changed) {
        static uint8_t scene[FRAME_BYTES];
        if (read_pbm(directory, room_assets[pet][motion.scene], initial ? layer : scene) < 0)
            return -1;
        if (!initial)
            copy_tile(layer, scene, 0, ROOM_SCENE_Y, 0, ROOM_SCENE_Y, WIDTH, ROOM_SCENE_BOTTOM - ROOM_SCENE_Y);
        if (update_room_region(screen, layer, initial, 0, ROOM_SCENE_Y, WIDTH, ROOM_SCENE_BOTTOM) < 0)
            return -1;
    }
    int ready = view.stage == TIMER_OFF, old_ready = old.stage == TIMER_OFF;
    if (initial || ready != old_ready) {
        fill_tile(layer, 24, ROOM_NAV_TOP, 584, ROOM_NAV_BOTTOM - ROOM_NAV_TOP, 0);
        copy_tile(layer, atlas, 32, NAV_Y, ROOM_ATLAS_NAV_X, ROOM_ATLAS_NAV_Y, 144, NAV_HEIGHT);
        copy_tile(layer, atlas, 176, 31, 0, 0, 280, ROOM_STATUS_HEIGHT);
        fill_tile(layer, 40, 92, 552, 2, 0xff);
        if (ready)
            copy_tile(layer, atlas, ROOM_PRESET_X, NAV_Y, ROOM_ATLAS_NAV_X + 144, ROOM_ATLAS_NAV_Y, 120, NAV_HEIGHT);
        if (update_room_region(screen, layer, initial, 24, ROOM_NAV_TOP, 608, ROOM_NAV_BOTTOM) < 0)
            return -1;
    }
    int strip = room_strip(view);
    int done = room_done(view.stage), old_done = room_done(old.stage);
    if (initial || strip != room_strip(old)) {
        if (done || ready)
            fill_tile(layer, 176, ROOM_STATUS_Y, 280, ROOM_STATUS_HEIGHT, 0);
        else
            copy_tile(layer, atlas, 176, ROOM_STATUS_Y, 0, strip * ROOM_STATUS_HEIGHT, 280, ROOM_STATUS_HEIGHT);
        if (update_room_region(screen, layer, initial, 176, ROOM_STATUS_Y, 456, ROOM_STATUS_Y + ROOM_STATUS_HEIGHT) < 0)
            return -1;
    }
    int action = room_action_tile(view);
    if (initial || action != room_action_tile(old)) {
        copy_tile(layer, atlas, ROOM_ACTION_X, ROOM_ACTION_Y, ROOM_ATLAS_ACTION_X,
                  action * ROOM_ACTION_HEIGHT, ROOM_ACTION_WIDTH, ROOM_ACTION_HEIGHT);
        if (update_room_region(screen, layer, initial, ROOM_ACTION_X, ROOM_ACTION_Y,
                               ROOM_ACTION_X + ROOM_ACTION_WIDTH, ROOM_ACTION_Y + ROOM_ACTION_HEIGHT) < 0)
            return -1;
    }
    int minutes = room_minutes(view);
    if (initial || minutes != room_minutes(old) || (strip != room_strip(old) && (done || old_done))) {
        fill_tile(layer, 112, ROOM_DIGITS_Y, 408, 80, 0);
        if (done) {
            fill_tile(layer, 120, ROOM_DIGITS_Y, 392, 80, 0xff);
            fill_tile(layer, 112, ROOM_DIGITS_Y + 4, 408, 72, 0xff);
            copy_tile(layer, atlas, 176, ROOM_DIGITS_Y + 20, 0, strip * ROOM_STATUS_HEIGHT, 280, ROOM_STATUS_HEIGHT);
        } else {
            if (minutes >= 10)
                copy_tile(layer, atlas, 232, ROOM_DIGITS_Y, (minutes / 10) * 56, ROOM_ATLAS_DIGITS_Y, 56, 80);
            copy_tile(layer, atlas, minutes >= 10 ? 288 : 264, ROOM_DIGITS_Y,
                      (minutes % 10) * 56, ROOM_ATLAS_DIGITS_Y, 56, 80);
            copy_tile(layer, atlas, minutes >= 10 ? 352 : 328, ROOM_DIGITS_Y + 28,
                      ROOM_ATLAS_UNIT_X, ROOM_ATLAS_WAIT_Y, 104, 52);
        }
        if (update_room_region(screen, layer, initial, 112, ROOM_DIGITS_Y, 520, ROOM_DIGITS_Y + 80) < 0)
            return -1;
    }
    if (initial || ready != old_ready || view.round != old.round || view.preset != old.preset) {
        fill_tile(layer, 144, ROOM_CONTEXT_Y, 344, ROOM_CONTEXT_HEIGHT, 0);
        copy_tile(layer, atlas, ready ? 312 : 232, ROOM_CONTEXT_Y, 0,
                  ROOM_ATLAS_CONTEXT_Y + 28 * view.round, 160, ROOM_CONTEXT_HEIGHT);
        if (ready)
            copy_tile(layer, atlas, 152, ROOM_CONTEXT_Y, 0,
                      ROOM_ATLAS_CONTEXT_Y + 28 * (CYCLE_ROUNDS + view.preset), 160, ROOM_CONTEXT_HEIGHT);
        if (update_room_region(screen, layer, initial, 144, ROOM_CONTEXT_Y, 488,
                               ROOM_CONTEXT_Y + ROOM_CONTEXT_HEIGHT) < 0)
            return -1;
    }
    int progress = room_progress(view);
    if (initial || ready != old_ready || done != old_done || progress != room_progress(old)) {
        fill_tile(layer, 120, ROOM_PROGRESS_Y, 392, 32, 0);
        if (!ready)
            for (int index = 0; index < 5; ++index) {
                int ink = index < progress;
                if (done)
                    fill_tile(layer, 120 + index * 80, ROOM_PROGRESS_Y, 72, 26, 0xff);
                else
                    fill_tile(layer, 184 + index * 56, ROOM_PROGRESS_Y + (ink ? 10 : 12),
                          40, ink ? 6 : 2, 0xff);
            }
        if (update_room_region(screen, layer, initial, 120, ROOM_PROGRESS_Y, 512, ROOM_PROGRESS_Y + 32) < 0)
            return -1;
    }
    if (initial || view.choosing != old.choosing) {
        fill_tile(layer, ROOM_MENU_X, ROOM_MENU_Y, 536, ROOM_MENU_HEIGHT, 0);
        if (view.choosing) {
            static const enum preset choice_order[] = {SHORT, CLASSIC, LONG};
            for (int i = 0; i < PRESET_COUNT; ++i) {
                int x = ROOM_MENU_X + i * ROOM_MENU_STEP;
                int y = ROOM_ATLAS_MENU_Y + (view.preset == choice_order[i] ? ROOM_MENU_HEIGHT : 0);
                copy_tile(layer, atlas, x, ROOM_MENU_Y, x, y, ROOM_MENU_WIDTH, ROOM_MENU_HEIGHT);
            }
        }
        if (update_room_region(screen, layer, initial, ROOM_MENU_X, ROOM_MENU_Y, ROOM_MENU_X + 536,
                               ROOM_MENU_Y + ROOM_MENU_HEIGHT) < 0)
            return -1;
    }
    if (initial || old_wait != wait) {
        if (wait)
            copy_tile(layer, atlas, 424, ROOM_WAIT_Y, ROOM_ATLAS_WAIT_X, ROOM_ATLAS_WAIT_Y, 176, 44);
        else
            fill_tile(layer, 424, ROOM_WAIT_Y, 176, 44, 0);
        if (update_room_region(screen, layer, initial, 424, ROOM_WAIT_Y, 600, ROOM_WAIT_Y + 44) < 0)
            return -1;
    }
    if (initial) {
        paint_region(screen, layer, 0, 0, WIDTH, HEIGHT);
        return refresh(screen, 0);
    }
    return 0;
}

static void closed_eye(uint8_t *bits, int x, int y, int width, int height)
{
    for (int row = y; row < y + height; ++row) {
        for (int col = x; col < x + width; ++col) {
            uint8_t *byte = &bits[row * (WIDTH / 8) + col / 8];
            unsigned mask = 0x80u >> (col % 8);
            if (row == y + height / 2 && col > x + 1 && col < x + width - 2)
                *byte |= mask;
            else
                *byte &= ~mask;
        }
    }
}

static uint8_t reverse_bits(uint8_t value)
{
    value = (value >> 4) | (value << 4);
    value = ((value & 0xcc) >> 2) | ((value & 0x33) << 2);
    return ((value & 0xaa) >> 1) | ((value & 0x55) << 1);
}

static int paint_motion(const struct screen *screen, const uint8_t *bits, enum motion motion,
                        int pet, const struct movement *move, int ground)
{
    enum { ROW_BYTES = WIDTH / 8 };
    uint8_t frame[ROW_BYTES * ROAM_BOTTOM];
    memcpy(frame, bits, sizeof frame);
    if (motion == BLINK) {
        if (pet) {
            closed_eye(frame, 263, 260, 25, 26);
        } else {
            closed_eye(frame, 340, 268, 17, 23);
            closed_eye(frame, 371, 266, 11, 18);
        }
    } else if (motion == JUMP || motion == NOD) {
        int feet = ground ? PET_GROUND : 392;
        for (int y = PET_TOP; y < feet; ++y) {
            int source = motion == JUMP ? y + 19 :
                PET_TOP + (y - PET_TOP - 13) * (feet - PET_TOP) / (feet - PET_TOP - 13);
            uint8_t *row = frame + y * (WIDTH / 8);
            if (source >= PET_TOP && source < feet)
                memcpy(row, bits + source * (WIDTH / 8), WIDTH / 8);
            else
                memset(row, 0, WIDTH / 8);
        }
    }
    unsigned left = WIDTH, top = ROAM_BOTTOM, right = 0, bottom = 0;
    for (int y = TOOLBAR_BOTTOM; y < ROAM_BOTTOM; ++y) {
        const uint8_t *row = frame + y * ROW_BYTES;
        uint32_t *first = (void *)(screen->map + y * 2 * screen->fixed.line_length);
        uint32_t *second = (void *)((uint8_t *)first + screen->fixed.line_length);
        for (int col = 0; col < ROW_BYTES; ++col) {
            int source = col - move->x / 8;
            uint8_t byte = 0;
            if (source >= 0 && source < ROW_BYTES)
                byte = move->mirror ? reverse_bits(row[ROW_BYTES - 1 - source]) : row[source];
            /* Draw one stationary walking surface after translating the sprite. */
            if (ground && y >= PET_GROUND && y < PET_GROUND + 2 && col >= 11 && col < 68)
                byte |= 0x30;
            for (unsigned bit = 0; bit < 8; ++bit) {
                unsigned x = col * 8 + bit;
                uint32_t color = byte & (0x80u >> bit) ? 0xff000000 : 0xffffffff;
                if (first[2 * x] == color)
                    continue;
                first[2 * x] = first[2 * x + 1] = second[2 * x] = second[2 * x + 1] = color;
                if (x < left)
                    left = x;
                if (x >= right)
                    right = x + 1;
                if ((unsigned)y < top)
                    top = y;
                bottom = y + 1;
            }
        }
    }
    return right ? refresh_region(screen, 0, left & ~7u, top, (right + 7) & ~7u, bottom) : 0;
}

static int paint_bobo(const struct screen *screen, const char *directory, struct bobo_motion *bobo,
                      const struct movement *move, const uint8_t *bits, int entire)
{
    static const char *const atlases[] = {NULL, "bobo-motion-roam", "bobo-motion-tap",
                                         "bobo-motion-work", "bobo-motion-wait", "bobo-motion-done",
                                         "bobo-motion-ear", "bobo-motion-key", "bobo-motion-glance", "bobo-motion-rest",
                                         "bobo-motion-search"};
    enum { ROW = WIDTH / 8, W = BOBO_W * 3 / 2, H = BOBO_H * 3 / 2 };
    uint8_t layer[ROW * ROAM_BOTTOM] = {0};
    struct bobo_box box = {WIDTH, ROAM_BOTTOM, 0, 0};
    if (bobo->clip != BOBO_NONE && bobo->cached_clip != bobo->clip &&
        read_pbm(directory, atlases[bobo->clip], bobo->atlas) == 0)
        bobo->cached_clip = bobo->clip;
    if (bobo->clip != BOBO_NONE && bobo->cached_clip == bobo->clip) {
        int tile_x = bobo->index % 3 * BOBO_W;
        int tile_y = bobo->index / 3 * BOBO_H;
        int origin = (WIDTH - W) / 2 + move->x;
        for (int y = TOOLBAR_BOTTOM; y < BOBO_TOP + H; ++y) {
            int source_y = (y - BOBO_TOP) * 2 / 3;
            const uint8_t *source = bobo->atlas + (tile_y + source_y) * ROW + tile_x / 8;
            uint8_t *row = layer + y * ROW;
            for (int column = 0; column < W; ++column) {
                int source_x = (move->mirror ? W - 1 - column : column) * 2 / 3;
                if ((bobo->clip == BOBO_WAIT || bobo->clip == BOBO_GLANCE) && bobo->hide_calculator &&
                    source_y >= 132 && source_y < 167 && source_x >= 27 && source_x < 63)
                    continue;
                if (!(source[source_x / 8] & (0x80u >> (source_x % 8))))
                    continue;
                int x = origin + column;
                row[x / 8] |= 0x80u >> (x % 8);
                if (x < box.left) box.left = x;
                if (x >= box.right) box.right = x + 1;
                if (y < box.top) box.top = y;
                box.bottom = y + 1;
            }
        }
        for (int y = PET_GROUND; y < PET_GROUND + 2; ++y)
            for (int x = 11; x < 68; ++x)
                layer[y * ROW + x] |= 0x30;
    } else {
        memcpy(layer, bits, sizeof layer);
        /* Include both kinds of baseline when changing to a fallback pose. */
        box = (struct bobo_box){88, TOOLBAR_BOTTOM, 544, ROAM_BOTTOM};
    }
    struct bobo_box old = bobo->previous;
    bobo->previous = box;
    if (entire) {
        paint_region(screen, layer, 0, TOOLBAR_BOTTOM, WIDTH, ROAM_BOTTOM);
        return 0;
    }
    if (old.right) {
        if (old.left < box.left) box.left = old.left;
        if (old.top < box.top) box.top = old.top;
        if (old.right > box.right) box.right = old.right;
        if (old.bottom > box.bottom) box.bottom = old.bottom;
    }
    if (!old.right || (old.bottom == ROAM_BOTTOM) != (bobo->previous.bottom == ROAM_BOTTOM))
        box = (struct bobo_box){0, TOOLBAR_BOTTOM, WIDTH, ROAM_BOTTOM};
    if (!box.right)
        return 0;
    int left = box.left & ~7, right = (box.right + 7) & ~7;
    paint_region(screen, layer, left, box.top, right, box.bottom);
    return refresh_region(screen, 0, left, box.top, right, box.bottom);
}

static int read_bitmap_asset(const char *directory, const char *name, uint8_t *bits,
                             const char *expected, size_t bytes)
{
    char path[4096], header[32];
    size_t header_size = strlen(expected);
    int length = snprintf(path, sizeof path, "%s/fullscreen/%s.pbm.kdp", directory, name);
    if (header_size > sizeof header || length < 0 || (size_t)length >= sizeof path)
        return -1;
    FILE *file = fopen(path, "rb");
    if (!file)
        return -1;
    int valid = fread(header, 1, header_size, file) == header_size &&
        !memcmp(header, expected, header_size) &&
        fread(bits, 1, bytes, file) == bytes && fgetc(file) == EOF;
    fclose(file);
    return valid ? 0 : -1;
}

static int read_pbm(const char *directory, const char *name, uint8_t *bits)
{
    if (kobo_english() && has_english_asset(name)) {
        char english[64];
        snprintf(english, sizeof english, "%s-en", name);
        return read_bitmap_asset(directory, english, bits, pbm_header, FRAME_BYTES);
    }
    return read_bitmap_asset(directory, name, bits, pbm_header, FRAME_BYTES);
}

static int read_room_motion(const char *directory, const char *name, int frames, uint8_t *bits)
{
    char header[32];
    snprintf(header, sizeof header, "P4\n%d %d\n", ROOM_MOTION_WIDTH, ROOM_MOTION_HEIGHT * frames);
    return read_bitmap_asset(directory, name, bits, header, ROOM_MOTION_FRAME_BYTES * frames);
}

static int read_market_walk(const char *directory, uint8_t *bits)
{
    return read_bitmap_asset(directory, "boboview-walk", bits, "P4\n48 216\n", MARKET_WALK_BYTES);
}

static int local_frame(const char *directory, int pet, const char *state, uint8_t *bits)
{
    char name[48];
    const char *id = pet ? "striped-mouse" : "rice-mouse";
    snprintf(name, sizeof name, "%s-%s", id, state);
    return read_pbm(directory, name, bits);
}

static void market_disconnect(struct market *market)
{
    if (market->fd >= 0)
        close(market->fd);
    market->fd = -1;
}

static int market_connect(struct market *market, int64_t now)
{
    market->next = now + MARKET_INTERVAL;
    market->due = now + 3500;
    market->sent = market->used = 0;
    market->fd = open_boboview_frame(market->etag, market->request, sizeof market->request);
    market->reconnect = kobo_reconnect_active();
    return market->fd;
}

static int detail_connect(struct market *detail, int slot, int64_t now)
{
    detail->next = now + MARKET_INTERVAL;
    detail->due = now + 3500;
    detail->sent = detail->used = 0;
    detail->fd = open_boboview_detail(slot, detail->revision, detail->etag, detail->request, sizeof detail->request);
    return detail->fd;
}

static void read_market_headers(struct market *market, const char *headers, const char *end)
{
    static const char prefix[] = "\r\nX-BoboView-Revision: ";
    static const char count[] = "\r\nX-BoboView-Count: ";
    static const char pending[] = "\r\nX-BoboView-Pending: ";
    const char *marker = strstr(headers, pending);
    market->pending = marker && marker < end && (size_t)(end - marker) >= sizeof pending + 2 &&
                      !strncmp(marker + sizeof pending - 1, "1\r\n", 3);
    const char *digest = strstr(headers, prefix), *size = strstr(headers, count);
    if (digest && size && digest < end && size < end &&
        (size_t)(end - digest) >= sizeof prefix + 65 && (size_t)(end - size) >= sizeof count + 2) {
        digest += sizeof prefix - 1;
        size += sizeof count - 1;
        if (strspn(digest, "0123456789abcdef") == 64 && digest[64] == '\r' &&
            *size >= '0' && *size <= '6' && size[1] == '\r') {
            memcpy(market->revision, digest, 64);
            market->revision[64] = '\0';
            market->count = *size - '0';
        }
    }
}

/* Returns 0 while reading, 1 for a conditional hit, and 2 for a new bitmap. */
static int read_market_exchange(struct market *market, int64_t now, const uint8_t **frame)
{
    if (now >= market->due)
        return -1;
    size_t length = strlen(market->request);
    if (market->sent < length) {
        int error = 0;
        socklen_t size = sizeof error;
        if (getsockopt(market->fd, SOL_SOCKET, SO_ERROR, &error, &size) < 0 || error)
            return -1;
        ssize_t sent = send(market->fd, market->request + market->sent,
                            length - market->sent, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (sent < 0)
            return errno == EAGAIN || errno == EINTR ? 0 : -1;
        if (sent == 0)
            return -1;
        market->sent += (size_t)sent;
        if (market->sent < length)
            return 0;
    }
    char *reply = market->reply;
    while (market->used < sizeof market->reply - 1) {
        ssize_t got = recv(market->fd, reply + market->used,
                           sizeof market->reply - market->used - 1, MSG_DONTWAIT);
        if (got < 0)
            return errno == EAGAIN || errno == EINTR ? 0 : -1;
        if (got > 0) {
            market->used += (size_t)got;
            continue;
        }
        reply[market->used] = '\0';
        char *body = strstr(reply, "\r\n\r\n");
        int status;
        if (!body || sscanf(reply, "HTTP/%*s %d", &status) != 1 ||
            !kobo_reconnect_reply(market->request, reply, market->used))
            return -1;
        if (status == 304 && *market->etag) {
            read_market_headers(market, reply, body + 4);
            return 1;
        }
        const char *tag = strstr(reply, "\r\nETag: \"");
        body += 4;
        size_t header = sizeof pbm_header - 1;
        if (status != 200 || !tag || tag >= body ||
            (size_t)(reply + market->used - body) != header + FRAME_BYTES ||
            memcmp(body, pbm_header, header))
            return -1;
        tag += strlen("\r\nETag: ");
        if (body - tag < ETAG_BYTES || tag[65] != '"' || tag[66] != '\r' ||
            strspn(tag + 1, "0123456789abcdef") != 64)
            return -1;
        memcpy(market->etag, tag, ETAG_BYTES - 1);
        market->etag[ETAG_BYTES - 1] = '\0';
        read_market_headers(market, reply, body);
        *frame = (const uint8_t *)body + header;
        return 2;
    }
    return -1;
}

static int market_exchange(struct market *market, int64_t now, const uint8_t **frame)
{
    int result = read_market_exchange(market, now, frame);
    if (result < 0)
        kobo_reconnect_failed(market->request);
    return result;
}

static void read_pet_headers(const char *reply, const char *body, enum pose *pose,
                             struct reply_page *page)
{
    const char *state = strstr(reply, "\r\nX-Kobo-Pet-State: ");
    *pose = OTHER_POSE;
    if (state && state < body) {
        state += strlen("\r\nX-Kobo-Pet-State: ");
        if (!strncmp(state, "idle\r\n", 6))
            *pose = IDLE_POSE;
        else if (!strncmp(state, "working\r\n", 9))
            *pose = WORK_POSE;
        else if (!strncmp(state, "waiting_approval\r\n", 18))
            *pose = ATTENTION_POSE;
        else if (!strncmp(state, "failed\r\n", 8))
            *pose = FAILED_POSE;
        else if (!strncmp(state, "done\r\n", 6))
            *pose = DONE_POSE;
    }
    if (*pose != DONE_POSE)
        return;
    const char *done = strstr(reply, "\r\nX-Kobo-Pet-Completion: ");
    if (done && done < body)
        sscanf(done + strlen("\r\nX-Kobo-Pet-Completion: "), "%16[0-9a-f]", page->id);
    if (strlen(page->id) != 16)
        return;
    const char *note = strstr(reply, "\r\nX-Kobo-Desk-Note: ");
    if (note && note < body) {
        note += strlen("\r\nX-Kobo-Desk-Note: ");
        if (!strncmp(note, "visible\r\n", 9))
            page->note = NOTE_VISIBLE;
        else if (!strncmp(note, "available\r\n", 11))
            page->note = NOTE_AVAILABLE;
    }
    const char *pagination = strstr(reply, "\r\nX-Kobo-Reply-Page: ");
    int index, count, top;
    if (pagination && pagination < body &&
        sscanf(pagination + strlen("\r\nX-Kobo-Reply-Page: "), "%3d/%3d;%3d", &index, &count, &top) == 3 &&
        index > 0 && index <= count && top >= 536 && top <= 614) {
        page->page = index;
        page->count = count;
        page->top = top;
    }
}

static int desk_connect(struct market *fetch, int pet, const struct reply_page *reply, int page,
                        int show_note, const char *etag, int64_t now)
{
    memcpy(fetch->etag, etag, strlen(etag) + 1);
    fetch->due = now + 1800;
    fetch->sent = fetch->used = 0;
    fetch->fd = open_desk_frame(pet, reply->id, page, show_note, etag, fetch->request, sizeof fetch->request);
    return fetch->fd;
}

/* A desk snapshot uses the same nonblocking conditional transfer as boboView. */
static int desk_exchange(struct market *fetch, int64_t now, const uint8_t **frame, enum pose *pose,
                         struct reply_page *page)
{
    int result = market_exchange(fetch, now, frame);
    if (result == 2)
        read_pet_headers(fetch->reply, (const char *)*frame - (sizeof pbm_header - 1), pose, page);
    return result;
}

struct touch_state {
    int x, y, slot, released, pressed, started, start_x, start_y, moved;
};

static enum control hit_control(int x, int y, int demo, int pet_offset, struct toolbar_view view)
{
    if (view.panel == MARKET || view.panel == MARKET_DETAIL) {
        if (x >= 464 && x <= 608 && y >= 34 && y <= 80)
            return CLOSE_PANEL;
        if (view.panel == MARKET && x >= 24 && x < 608 && y >= 120 && y < 786) {
            int column = (x - 24) / 304, row = (y - 120) / 228, slot = row * 2 + column;
            if ((x - 24) % 304 < 280 && (y - 120) % 228 < 210 && slot < view.market_count)
                return MARKET_CARD_FIRST + slot;
        }
        return NONE;
    }
    if (view.panel == ROOM) {
        if (y >= NAV_Y && y < NAV_Y + NAV_HEIGHT && x >= 32 && x <= 208)
            return CLOSE_PANEL;
        if (view.stage == TIMER_OFF && y >= NAV_Y && y < NAV_Y + NAV_HEIGHT &&
            x >= ROOM_PRESET_X && x < ROOM_PRESET_X + 120)
            return TOGGLE_PRESETS;
        if (view.choosing) {
            int offset = x - ROOM_MENU_X;
            if (y >= ROOM_MENU_Y && y < ROOM_MENU_Y + ROOM_MENU_HEIGHT && offset >= 0 &&
                offset / ROOM_MENU_STEP < PRESET_COUNT && offset % ROOM_MENU_STEP < ROOM_MENU_WIDTH)
                return CHOOSE_SHORT + offset / ROOM_MENU_STEP;
            return DISMISS_PRESETS;
        }
        if (y < ROOM_ACTION_Y + 2 || y > ROOM_ACTION_Y + 52)
            return NONE;
        int running = view.stage == FOCUS || view.stage == BREAK;
        if (running && x >= 336 && x < ROOM_ACTION_X + ROOM_ACTION_WIDTH)
            return END_TIMER;
        if (running ? x >= 144 && x < 328 : x >= 192 && x < 440) {
            if (running)
                return view.paused ? RESUME_TIMER : PAUSE_TIMER;
            return view.stage == FOCUS_DONE ? START_BREAK : START_FOCUS;
        }
        return NONE;
    }
    if (y >= NAV_Y && y < NAV_Y + NAV_HEIGHT) {
        if (x >= 488 && x <= 600)
            return EXIT;
        if (x >= 32 && x <= 90)
            return SHOW_TIMER;
        if (x >= 104 && x <= 164)
            return SHOW_MARKET;
    }
    if (view.notice == RECONNECT_OFFLINE && x >= 55 && x <= 238 && y >= 690 && y <= 747)
        return NETWORK_RETRY;
    if (demo && y >= 777 && y <= 823 && x >= 34 && x <= 592) {
        int offset = x - 34;
        if (offset % 144 <= 126)
            return FIRST_DEMO + offset / 144;
    }
    if (x - pet_offset >= 168 && x - pet_offset <= 464 && y >= 176 && y <= PET_GROUND)
        return PET_TAP;
    return NONE;
}

static int read_control(int fd, unsigned rotation, int demo, struct touch_state *touch,
                        int pet_offset, struct toolbar_view view, const struct reply_page *reply, int *tap_x)
{
    static unsigned logged_releases;
    struct input_event event;
    while (read(fd, &event, sizeof event) == sizeof event) {
        /* The Libra H2O's Snow protocol can report lift only as BTN_TOUCH=0. */
        if (event.type == EV_KEY && event.code == BTN_TOUCH) {
            if (event.value == 0)
                touch->released = 1;
            else if (event.value == 1)
                touch->pressed = 1;
            continue;
        }
        if (event.type == EV_ABS && event.code == ABS_MT_SLOT)
            touch->slot = event.value;
        if (event.type == EV_ABS && touch->slot == 0) {
            switch (event.code) {
            case ABS_MT_POSITION_X: touch->x = event.value; break;
            case ABS_MT_POSITION_Y: touch->y = event.value; break;
            case ABS_MT_TRACKING_ID:
                if (event.value >= 0) {
                    touch->pressed = 1;
                } else {
                    touch->released = 1;
                }
                break;
            }
        }
        if (event.type == EV_SYN && event.code == SYN_DROPPED) {
            *touch = (struct touch_state){.x = -1, .y = -1};
            continue;
        }
        if (event.type != EV_SYN || event.code != SYN_REPORT)
            continue;
        int raw_x = touch->x, raw_y = touch->y;
        if (!touch->pressed || raw_x < 0 || raw_x >= SCREEN_H || raw_y < 0 || raw_y >= SCREEN_W) {
            if (touch->released)
                *touch = (struct touch_state){.x = -1, .y = -1, .slot = touch->slot};
            continue;
        }
        int x = (rotation == 0 ? SCREEN_W - 1 - raw_y : raw_y) / 2;
        int y = (rotation == 0 ? raw_x : SCREEN_H - 1 - raw_x) / 2;
        if (!touch->started) {
            touch->start_x = x;
            touch->start_y = y;
            touch->started = 1;
        }
        int start_x = touch->start_x, start_y = touch->start_y;
        int dx = x - start_x, dy = y - start_y;
        int width = dx < 0 ? -dx : dx, height = dy < 0 ? -dy : dy;
        touch->moved |= width >= TAP_SLOP || height >= TAP_SLOP;
        if (!touch->released)
            continue;
        int moved = touch->moved;
        *touch = (struct touch_state){.x = -1, .y = -1, .slot = touch->slot};
        int in_reply = reply->count > 1 && reply->note != NOTE_VISIBLE && view.panel == CLOSED &&
                       view.notice == RECONNECT_HIDDEN &&
                       start_x >= REPLY_LEFT && start_x < REPLY_RIGHT &&
                       start_y >= reply->top && start_y <= REPLY_RAIL_BOTTOM;
        if (moved) {
            if (in_reply && height >= SWIPE_MIN && height > width)
                return dy < 0 ? REPLY_NEXT : REPLY_PREVIOUS;
            continue;
        }
        if (in_reply && start_x >= REPLY_RAIL_X)
            return start_y >= (reply->top + REPLY_RAIL_BOTTOM) / 2 ? REPLY_NEXT : REPLY_PREVIOUS;
        if (reply->note != NO_NOTE && view.panel == CLOSED &&
            view.notice == RECONNECT_HIDDEN &&
            start_x >= NOTE_HIT_LEFT && start_x < NOTE_HIT_RIGHT &&
            start_y >= NOTE_HIT_TOP && start_y < NOTE_HIT_BOTTOM)
            return TOGGLE_NOTE;
        if (logged_releases < 4) {
            ++logged_releases;
            fprintf(stderr, "Fullscreen touch: (%d,%d) at rotation %u.\n", x, y, rotation);
        }
        enum control control = hit_control(start_x, start_y, demo, pet_offset, view);
        if (control != NONE) {
            *tap_x = x;
            return control;
        }
    }
    return NONE;
}

static const unsigned short exit_codes[] = {
    KEY_POWER, KEY_PAGEUP, KEY_PAGEDOWN, KEY_F23, KEY_F24
};

static int open_keys(void)
{
    for (int i = 0; i < 16; ++i) {
        char path[32];
        snprintf(path, sizeof path, "/dev/input/event%d", i);
        int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0)
            continue;
        unsigned char keys[KEY_MAX / 8 + 1] = {0};
        if (ioctl(fd, EVIOCGBIT(EV_KEY, sizeof keys), keys) >= 0) {
            for (size_t j = 0; j < sizeof exit_codes / sizeof exit_codes[0]; ++j) {
                unsigned short code = exit_codes[j];
                if (!(keys[code / 8] & (1u << (code % 8))))
                    continue;
                if (ioctl(fd, EVIOCGRAB, 1) == 0) {
                    fprintf(stderr, "Physical exit key device: %s.\n", path);
                    return fd;
                }
                break;
            }
        }
        close(fd);
    }
    return -1;
}

static int exit_key(int fd)
{
    struct input_event event;
    while (read(fd, &event, sizeof event) == sizeof event) {
        if (event.type != EV_KEY || event.value != 0)
            continue;
        for (size_t i = 0; i < sizeof exit_codes / sizeof exit_codes[0]; ++i) {
            if (event.code == exit_codes[i])
                return 1;
        }
    }
    return 0;
}

static int idle_delay(void)
{
    return 5000 + rand() % 5001;
}

static void face(struct movement *move, int pet, int left)
{
    move->mirror = left != pet;
}

static void start_walk(struct movement *move, int pet)
{
    int direction = rand() % 2 ? -1 : 1;
    if (WALK_LIMIT - direction * move->x < 3 * STRIDE)
        direction = -direction;
    int capacity = (WALK_LIMIT - direction * move->x) / STRIDE;
    int maximum = capacity < 5 ? capacity : 5;
    move->direction = direction;
    move->steps = 3 + rand() % (maximum - 2);
    move->foot = 0;
    move->pace = 330 + rand() % 91;
    move->investigate = rand() % 3 != 0;
    face(move, pet, direction < 0);
}

static int advance_motion(const struct screen *screen, const char *directory, int pet,
                          struct movement *move, const uint8_t *base, int ground,
                          const uint8_t *work_ready)
{
    uint8_t variant_frame[FRAME_BYTES];
    const uint8_t *frame = base;
    const char *variant = NULL;
    enum motion motion = NO_MOTION;
    int duration = 0;
    switch (move->phase) {
    case WORK_INTRO: {
        static const char *const sequence[] = {"work-pull", "work-press", NULL, "work-press"};
        int step = move->work_step++;
        variant = sequence[step];
        if (!variant)
            frame = work_ready;
        if (step == (int)(sizeof sequence / sizeof sequence[0]) - 1)
            move->phase = RESTORE;
        duration = 300;
        break;
    }
    case WALK_STEP:
        move->x += move->direction * STRIDE;
        variant = move->foot ? "walk-b" : "walk-a";
        move->foot ^= 1;
        if (--move->steps == 0)
            move->phase = LOOK_AROUND;
        duration = move->pace;
        break;
    case LOOK_AROUND:
        /* Pause on the final step, then glance back before investigating. */
        variant = move->foot ? "walk-a" : "walk-b";
        move->mirror = !move->mirror;
        move->phase = INVESTIGATE;
        duration = 480;
        break;
    case INVESTIGATE:
        variant = move->investigate ? "sniff" : "scratch";
        move->phase = SETTLE;
        duration = 640;
        break;
    case SETTLE:
        move->phase = STILL;
        break;
    case PET_NOD:
        motion = NOD;
        move->phase = RESTORE;
        duration = 400;
        break;
    case RESTORE:
    case STILL:
        move->phase = STILL;
        break;
    }
    if (variant && local_frame(directory, pet, variant, variant_frame) == 0)
        frame = variant_frame;
    if (paint_motion(screen, frame, motion, pet, move, ground) < 0)
        return -1;
    move->deadline = duration ? milliseconds() + duration : 0;
    return 0;
}

static int begins_work(enum pose previous, enum pose current)
{
    return current == WORK_POSE && previous != WORK_POSE && previous != ATTENTION_POSE;
}

static enum bobo_clip bobo_pose(enum pose pose)
{
    if (pose == WORK_POSE)
        return BOBO_WORK;
    if (pose == ATTENTION_POSE)
        return BOBO_WAIT;
    if (pose == DONE_POSE)
        return BOBO_DONE;
    return pose == IDLE_POSE ? BOBO_ROAM : BOBO_NONE;
}

static int bobo_short_gesture(enum bobo_clip clip)
{
    return clip >= BOBO_EAR && clip <= BOBO_REST;
}

static int bobo_frame_ms(enum bobo_clip clip, int index)
{
    if (bobo_short_gesture(clip))
        return 240;
    static const int holds[][BOBO_FRAMES] = {
        [BOBO_ROAM] = {[3] = 310, [5] = 370, [7] = 520, [8] = 340},
        [BOBO_TAP] = {[2] = 310, [5] = 430},
        [BOBO_WORK] = {[4] = 340, [7] = 320},
        [BOBO_WAIT] = {[5] = 460, [7] = 420},
        [BOBO_DONE] = {[2] = 300, [5] = 540, [7] = 400},
        [BOBO_SEARCH] = {180, 380, 200, 420, 270, 200, 200, 430, 300, 440},
    };
    int duration = holds[clip][index];
    return duration ? duration : 260;
}

static void bobo_start(struct bobo_motion *bobo, struct movement *move, enum bobo_clip clip,
                       int index, int64_t now)
{
    bobo->clip = clip;
    bobo->index = index;
    if (clip == BOBO_ROAM) {
        int direction = rand() % 2 ? -1 : 1;
        if (WALK_LIMIT - direction * move->x < BOBO_TRAVEL)
            direction = -direction;
        bobo->direction = direction;
        face(move, 1, direction < 0);
    }
    bobo->deadline = now + bobo_frame_ms(clip, index);
}

static void bobo_settle(struct bobo_motion *bobo, enum pose pose)
{
    bobo->clip = bobo_pose(pose);
    bobo->index = BOBO_FRAMES - 1;
    bobo->deadline = 0;
}

static int bobo_advance(struct bobo_motion *bobo, struct movement *move, enum pose pose, int64_t now)
{
    if (bobo->index == (bobo_short_gesture(bobo->clip) ? 2 : BOBO_FRAMES - 1)) {
        bobo->deadline = 0;
        if (bobo_short_gesture(bobo->clip) || (bobo->clip == BOBO_TAP && pose != IDLE_POSE)) {
            bobo_settle(bobo, pose);
            return 1;
        }
        return 0;
    }
    int index = ++bobo->index;
    if (bobo->clip == BOBO_ROAM) {
        static const int stride[BOBO_FRAMES] = {0, 8, 8, 8, 16, 16};
        move->x += stride[index] * bobo->direction;
    } else if (bobo->clip == BOBO_TAP && index == 3) {
        face(move, 1, bobo->tap_left);
    }
    bobo->deadline = now + bobo_frame_ms(bobo->clip, index);
    return 1;
}

static int bobo_quiet_ms(enum pose pose, int64_t now)
{
    int minimum = pose == IDLE_POSE ? 4000 : 5000;
    int span = pose == IDLE_POSE || pose == WORK_POSE ? 2001 : 3001;
    return minimum + now % span;
}

static enum bobo_clip bobo_gesture(enum pose pose, int *idle_ear)
{
    if (pose == IDLE_POSE) {
        enum bobo_clip clip = *idle_ear ? BOBO_EAR : BOBO_ROAM;
        *idle_ear = !*idle_ear;
        return clip;
    }
    return pose == WORK_POSE ? BOBO_KEY : pose == ATTENTION_POSE ? BOBO_GLANCE : BOBO_REST;
}

static int remember_completion(char recent[RECENT_COMPLETIONS][17], unsigned *next, const char *id)
{
    for (unsigned index = 0; index < RECENT_COMPLETIONS; ++index)
        if (!strcmp(recent[index], id))
            return 0;
    memcpy(recent[*next], id, 17);
    *next = (*next + 1) % RECENT_COMPLETIONS;
    return 1;
}

static int display_loop(const struct screen *screen, int touch_fd, int keys_fd,
                        const char *directory, int demo, int pet, uint8_t *bits)
{
    int scenario = 1, offline = !demo;
    int64_t last_contact = 0, next_fetch = 0;
    srand((unsigned)milliseconds() ^ (unsigned)getpid());
    int64_t next_idle = milliseconds() + (pet ? bobo_quiet_ms(IDLE_POSE, milliseconds()) : idle_delay());
    int idle_ear = 0;
    static const enum action idle_cycle[] = {WALK, IDLE_BLINK, WALK, EAR_TWITCH};
    size_t idle_index = 0;
    struct movement move = {0};
    struct bobo_motion bobo = {0};
    uint8_t variant_frame[FRAME_BYTES];
    uint8_t idle_frame[FRAME_BYTES];
    uint8_t atlas[FRAME_BYTES];
    uint8_t room_atlas[FRAME_BYTES], room_layer[FRAME_BYTES];
    static uint8_t reconnect_art[FRAME_BYTES];
    enum reconnect_notice cached_notice = RECONNECT_HIDDEN;
    int reconnect_ui = !demo && pet && kobo_reconnect_active();
    int64_t searching_until = 0;
    int search_animation_pending = 0;
    uint8_t work_ready[FRAME_BYTES];
    int has_work = !pet && local_frame(directory, pet, "work-ready", work_ready) == 0;
    int showing_work = 0;
    if (read_pbm(directory, "toolbar", atlas) < 0 ||
        read_pbm(directory, "room-ui", room_atlas) < 0) {
        fprintf(stderr, "Fullscreen UI asset missing or invalid. Reinstall boboCoding.\n");
        return -1;
    }
    struct pomodoro timer = {0};
    struct toolbar_view view = {0};
    struct room_motion room = {0};
    /* The fullscreen worker has a single display loop. Keep its large atlas off the stack. */
    static struct room_motion_atlas room_motion_atlas;
    room_motion_atlas.scene = ROOM_READY;
    int room_waiting = 0;
    struct market market = {.fd = -1};
    static struct market detail;
    static uint8_t detail_offline[FRAME_BYTES];
    detail.fd = -1;
    int detail_slot = 0;
    struct market_walk market_walk = {0};
    struct market pet_fetch = {.fd = -1};
    uint8_t market_offline[FRAME_BYTES];
    int use_idle_body = 0;
    static const enum pose demo_poses[] = {IDLE_POSE, WORK_POSE, ATTENTION_POSE, DONE_POSE};
    enum pose pose = demo ? demo_poses[scenario] : OTHER_POSE;
    enum pose last_online_pose = OTHER_POSE;
    char last_completion[17] = {0};
    char recent_completions[RECENT_COMPLETIONS][17] = {{0}};
    unsigned next_completion = 0;
    char etag[ETAG_BYTES] = {0};
    struct reply_page reply = {0};
    int reply_target = 0, requested_page = 0, toggle_note = 0;
    struct touch_state touch = {.x = -1, .y = -1};
    paint_region(screen, bits, 0, TOOLBAR_BOTTOM, WIDTH, HEIGHT);
    paint_region(screen, atlas, 0, 0, WIDTH, TOOLBAR_BOTTOM);
    if (refresh(screen, 1) < 0)
        return -1;

    while (!stopping) {
        struct market *transfer = view.panel == MARKET_DETAIL ? &detail : view.panel == MARKET ? &market : &pet_fetch;
        struct pollfd readers[] = {{.fd = touch_fd, .events = POLLIN},
                                   {.fd = keys_fd, .events = POLLIN},
                                   {.fd = transfer->fd,
                                    .events = transfer->sent < strlen(transfer->request) ? POLLOUT : POLLIN}};
        int64_t deadline = demo ? -1 : pet_fetch.fd >= 0 ? pet_fetch.due : next_fetch;
        if (view.panel == MARKET_DETAIL) {
            deadline = detail.fd >= 0 ? detail.due : detail.next;
        } else if (view.panel == MARKET) {
            deadline = demo ? -1 : market.fd >= 0 ? market.due : market.next;
            if (market_walk.next && (deadline < 0 || market_walk.next < deadline))
                deadline = market_walk.next;
        } else if (view.panel != ROOM) {
            int64_t motion_deadline = pet ? bobo.deadline : move.deadline;
            int deferred = !pet && move.deadline && pet_fetch.fd < 0 && !reply_target && !toggle_note;
            if (motion_deadline && (deferred || deadline < 0 || motion_deadline < deadline))
                deadline = motion_deadline;
        }
        if (view.panel == CLOSED && view.notice == RECONNECT_HIDDEN &&
            !move.deadline && !bobo.deadline && !showing_work &&
            (pose == IDLE_POSE || pose == DONE_POSE || (pet && (pose == WORK_POSE || pose == ATTENTION_POSE))) &&
            (deadline < 0 || next_idle < deadline))
            deadline = next_idle;
        int64_t now = milliseconds();
        if (view.panel == CLOSED && view.notice == RECONNECT_SEARCHING &&
            (deadline < 0 || searching_until < deadline))
            deadline = searching_until;
        if (view.panel == ROOM && room.deadline && (deadline < 0 || room.deadline < deadline))
            deadline = room.deadline;
        if (view.panel == ROOM && timer.reminder && (deadline < 0 || timer.reminder < deadline))
            deadline = timer.reminder;
        int64_t next_timer = view.panel == ROOM ? timer_wake(&timer, now) :
                             (timer.deadline ? timer.deadline : -1);
        if (next_timer >= 0 && (deadline < 0 || next_timer < deadline))
            deadline = next_timer;
        int64_t remaining = deadline - now;
        int timeout = deadline < 0 ? -1 : remaining > 0 ? (int)remaining : 0;
        int ready = poll(readers, 3, timeout);
        if ((ready < 0 && errno != EINTR) ||
            (readers[0].revents | readers[1].revents) & (POLLERR | POLLHUP | POLLNVAL))
            return -1;
        if (readers[1].revents & POLLIN && exit_key(keys_fd))
            return 0;
        int tap_x = 0;
        enum control control = readers[0].revents & POLLIN
            ? read_control(touch_fd, screen->var.rotate, demo, &touch, move.x, view, &reply, &tap_x) : NONE;
        if (control == EXIT)
            return 0;
        now = milliseconds();
        if (control == REPLY_PREVIOUS || control == REPLY_NEXT) {
            int wanted = (reply_target ? reply_target : reply.page) + (control == REPLY_NEXT ? 1 : -1);
            if (!toggle_note && wanted >= 1 && wanted <= reply.count) {
                reply_target = wanted == reply.page ? 0 : wanted;
                if (!requested_page || !reply_target) {
                    market_disconnect(&pet_fetch);
                    requested_page = 0;
                    next_fetch = now;
                }
            }
        } else if (control == TOGGLE_NOTE && !toggle_note) {
            market_disconnect(&pet_fetch);
            reply_target = requested_page = 0;
            toggle_note = 1;
            next_fetch = now;
        }
        if (control == NETWORK_RETRY) {
            market_disconnect(&pet_fetch);
            reply_target = requested_page = toggle_note = 0;
            kobo_reconnect_retry();
            searching_until = now + RECONNECT_NOTICE_MS;
            search_animation_pending = 1;
            next_fetch = now;
        }
        enum panel panel = toolbar_control(view.panel, &timer, control, now);
        struct toolbar_view updated = toolbar_view(panel, &timer, now);
        if (panel == MARKET_DETAIL) {
            if (view.panel != MARKET_DETAIL) {
                market_disconnect(&market);
                detail_slot = control - MARKET_CARD_FIRST;
                memcpy(detail.revision, market.revision, sizeof detail.revision);
                detail.next = now;
                detail.loaded = detail.offline = detail.pending = 0;
                *detail.etag = '\0';
                if (read_pbm(directory, "boboview-detail-loading", detail.bits) < 0 ||
                    read_pbm(directory, "boboview-detail-offline", detail_offline) < 0)
                    return -1;
                paint_region(screen, detail.bits, 0, 0, WIDTH, HEIGHT);
                if (refresh(screen, 0) < 0)
                    return -1;
            }
            const uint8_t *frame = NULL;
            int result = 0;
            if (detail.fd < 0 && now >= detail.next && detail_connect(&detail, detail_slot, now) < 0)
                result = -1;
            else if (detail.fd >= 0 && (readers[2].revents || now >= detail.due))
                result = market_exchange(&detail, now, &frame);
            if (result) {
                market_disconnect(&detail);
                if (result < 0)
                    detail.next = now + MARKET_DETAIL_RETRY;
                else if (detail.pending)
                    detail.next = now + MARKET_DETAIL_WAIT;
                if (paint_detail(screen, &detail, frame, detail_offline, result < 0) < 0)
                    return -1;
            }
            view = updated;
            continue;
        }
        if (panel == MARKET) {
            if (view.panel != MARKET) {
                if (view.panel == MARKET_DETAIL)
                    market_disconnect(&detail);
                if (!market.loaded) {
                    if (read_pbm(directory, demo ? "boboview-demo" : "boboview-empty", market.bits) < 0 ||
                        read_pbm(directory, "boboview-offline", market_offline) < 0)
                        return -1;
                    if (read_market_walk(directory, market_walk.atlas) == 0)
                        market_walk.next = now + MARKET_WALK_FIRST_MS;
                    market.loaded = 1;
                }
                paint_region(screen, market.bits, 0, 0, WIDTH, HEIGHT);
                if (market.offline)
                    paint_region(screen, market_offline, MARKET_OFFLINE_X, MARKET_FOOTER_Y, WIDTH, HEIGHT);
                if (market_walk.next) {
                    market_walk.x = MARKET_WALK_LEFT;
                    market_walk.direction = -1;
                    market_walk.frame = market_walk.steps = 0;
                    market_walk.next = now + MARKET_WALK_FIRST_MS;
                    paint_market_walk(screen, &market_walk, market_walk.x, 1);
                }
                if (refresh(screen, 0) < 0)
                    return -1;
                market.next = now;
                market_disconnect(&pet_fetch);
                reply_target = requested_page = toggle_note = 0;
                bobo.deadline = 0;
                if (!pet)
                    move = (struct movement){0};
            }
            if (!demo) {
                const uint8_t *frame = NULL;
                int result = 0;
                if (market.fd < 0 && now >= market.next && market_connect(&market, now) < 0)
                    result = -1;
                else if (market.fd >= 0 && (readers[2].revents || now >= market.due))
                    result = market_exchange(&market, now, &frame);
                if (result) {
                    market_disconnect(&market);
                    if (result < 0 && market.reconnect)
                        market.next = now + MARKET_DETAIL_RETRY;
                    if (paint_market(screen, &market, frame, market_offline, result < 0, market_walk.next != 0) < 0)
                        return -1;
                }
            }
            if (advance_market_walk(screen, &market_walk, now) < 0)
                return -1;
            updated.market_count = market.count;
            view = updated;
            continue;
        }
        int from_market = view.panel == MARKET;
        if (from_market) {
            market_disconnect(&market);
            next_fetch = 0;
        }
        int returning = (view.panel == ROOM && panel != ROOM) || from_market;
        if (returning)
            paint_region(screen, atlas, 0, 0, WIDTH, TOOLBAR_BOTTOM);
        enum motion motion = NO_MOTION;
        int start_work = 0;
        enum pose previous_pose = pose;
        if (control >= FIRST_DEMO) {
            int selected = control - FIRST_DEMO;
            if (selected == 3 && scenario != 3)
                motion = JUMP;
            scenario = selected;
        }
        int changed = control >= FIRST_DEMO;
        if (demo && changed) {
            if (local_frame(directory, pet, sample[scenario], bits) < 0)
                return -1;
            start_work |= begins_work(pose, demo_poses[scenario]);
            pose = demo_poses[scenario];
        } else if (!demo && !from_market) {
            int fetched = -2;
            struct reply_page incoming = {0};
            if (panel == ROOM && (requested_page || toggle_note)) {
                market_disconnect(&pet_fetch);
                reply_target = requested_page = toggle_note = 0;
                next_fetch = now;
            }
            if (pet_fetch.fd < 0 && now >= next_fetch &&
                (pet || reply_target || toggle_note || panel == ROOM ||
                 (!move.deadline && control != PET_TAP) || changed)) {
                next_fetch = now + FETCH_INTERVAL;
                requested_page = reply_target ? reply.page + (reply_target > reply.page ? 1 : -1) : 0;
                int page = requested_page ? requested_page : reply.page;
                int show_note = toggle_note ? reply.note == NOTE_AVAILABLE : reply.note == NOTE_VISIBLE;
                if (desk_connect(&pet_fetch, pet, &reply, page, show_note,
                                 requested_page || toggle_note ? "" : etag, now) < 0) {
                    if (requested_page)
                        reply_target = requested_page = 0;
                    else if (toggle_note)
                        toggle_note = 0;
                    else
                        fetched = -1;
                }
            } else if (pet_fetch.fd >= 0 && (readers[2].revents || now >= pet_fetch.due)) {
                const uint8_t *frame = NULL;
                enum pose received_pose = pose;
                int result = desk_exchange(&pet_fetch, now, &frame, &received_pose, &incoming);
                if (result) {
                    market_disconnect(&pet_fetch);
                    if (requested_page) {
                        if (result == 2 && received_pose == DONE_POSE &&
                            !strcmp(incoming.id, reply.id) && incoming.page == requested_page &&
                            incoming.top == reply.top && incoming.count == reply.count &&
                            incoming.note == reply.note) {
                            if (paint_reply(screen, bits, frame, reply.top) < 0)
                                return -1;
                            reply = incoming;
                            /* The next base poll reconciles any changes outside the reply rectangle. */
                            *etag = '\0';
                            last_contact = now;
                            if (reply_target == reply.page)
                                reply_target = 0;
                            else
                                next_fetch = now;
                        } else {
                            reply_target = 0;
                            if (result > 0)
                                next_fetch = now;
                        }
                        requested_page = 0;
                    } else {
                        if (result > 0)
                            fetched = 0;
                        else if (!toggle_note)
                            fetched = -1;
                        toggle_note = 0;
                        if (result == 2) {
                            int note_changed = panel != ROOM && received_pose == DONE_POSE &&
                                !strcmp(incoming.id, reply.id) && incoming.page == reply.page &&
                                (incoming.note == NOTE_VISIBLE || incoming.note != reply.note) &&
                                !memcmp(bits, frame, NOTE_BOX_TOP * (WIDTH / 8));
                            if (note_changed && paint_note_view(screen, bits, frame) < 0)
                                return -1;
                            int usage_only = 0;
                            fetched = memcmp(bits, frame, FRAME_BYTES) != 0;
                            if (fetched && panel == CLOSED && !returning && !offline &&
                                pose == WORK_POSE && received_pose == WORK_POSE) {
                                usage_only = paint_usage_only(screen, bits, frame);
                                if (usage_only < 0)
                                    return -1;
                            }
                            pose = received_pose;
                            reply = incoming;
                            memcpy(etag, pet_fetch.etag, ETAG_BYTES);
                            if (fetched)
                                memcpy(bits, frame, FRAME_BYTES);
                            if (note_changed || usage_only)
                                fetched = 0;
                        }
                    }
                }
            }
            if (fetched >= 0) {
                last_contact = milliseconds();
                searching_until = 0;
                search_animation_pending = 0;
                offline = 0;
                changed = changed || fetched > 0;
                start_work |= begins_work(last_online_pose, pose);
                last_online_pose = pose;
                if (pose == DONE_POSE && *incoming.id) {
                    int fresh = remember_completion(recent_completions, &next_completion, incoming.id);
                    if (pet ? fresh : strcmp(last_completion, incoming.id))
                        motion = JUMP;
                    memcpy(last_completion, incoming.id, sizeof last_completion);
                }
            } else if (reconnect_ui && fetched == -1) {
                if (!searching_until) {
                    searching_until = now + RECONNECT_NOTICE_MS;
                    search_animation_pending = 1;
                }
            } else if (fetched == -1 && reply.count <= 1 && reply.note == NO_NOTE &&
                       !offline && milliseconds() - last_contact >= 25000) {
                if (local_frame(directory, pet, "offline", bits) < 0)
                    return -1;
                *etag = '\0';
                reply = (struct reply_page){0};
                pose = OTHER_POSE;
                offline = changed = 1;
            }
        }
        if (panel == ROOM) {
            int waiting = (demo ? pose : last_online_pose) == ATTENTION_POSE;
            struct room_motion next = next_room_motion(pet, room, view, updated, now);
            if (timer.reminder && now >= timer.reminder) {
                timer.reminder = 0;
                if (pet && view.panel == ROOM && view.stage == updated.stage &&
                    room_done(updated.stage) && next.frame == ROOM_MOTION_FRAMES - 1)
                    next.frame = ROOM_MOTION_FRAMES;
            }
            int scene_changed = view.panel != ROOM || next.scene != room.scene || next.frame != room.frame;
            if (paint_room(screen, directory, room_atlas, room_layer, pet, &room_motion_atlas,
                           next, scene_changed, view, updated, room_waiting, waiting) < 0)
                return -1;
            if (scene_changed || view.paused != updated.paused || view.stage != updated.stage) {
                int duration = room_scene_duration(next, updated, now);
                next.deadline = duration ? milliseconds() + duration : 0;
                room = next;
            }
            view = updated;
            room_waiting = waiting;
            bobo.deadline = 0;
            if (!pet)
                move = (struct movement){0};
            continue;
        }
        if (searching_until)
            updated.notice = now < searching_until ? RECONNECT_SEARCHING : RECONNECT_OFFLINE;
        int notice_changed = view.notice != updated.notice;
        view = updated;
        if (pet) {
            int entire = returning;
            int draw_bobo = 1;
            int entering_wait = pose == ATTENTION_POSE && pose != previous_pose;
            if (view.notice != RECONNECT_HIDDEN) {
                if (notice_changed || entire) {
                    move.x = move.mirror = 0;
                    if (view.notice == RECONNECT_SEARCHING && search_animation_pending) {
                        bobo_start(&bobo, &move, BOBO_SEARCH, 0, now);
                    } else {
                        bobo.clip = BOBO_SEARCH;
                        bobo.index = BOBO_FRAMES - 1;
                        bobo.deadline = 0;
                    }
                    search_animation_pending = 0;
                } else {
                    draw_bobo = bobo.deadline && now >= bobo.deadline
                        ? bobo_advance(&bobo, &move, pose, now) : 0;
                }
            } else if (entire) {
                if (pose != ATTENTION_POSE)
                    bobo.hide_calculator = 0;
                bobo_settle(&bobo, pose);
                next_idle = now + bobo_quiet_ms(pose, now);
            } else if (motion == JUMP) {
                bobo_start(&bobo, &move, BOBO_DONE, 0, now);
            } else if (entering_wait) {
                bobo.hide_calculator = previous_pose != WORK_POSE;
                bobo_start(&bobo, &move, BOBO_WAIT, bobo.hide_calculator ? 4 : 0, now);
            } else if (start_work) {
                bobo_start(&bobo, &move, BOBO_WORK, 0, now);
            } else if (pose != previous_pose || notice_changed) {
                bobo_settle(&bobo, pose);
                next_idle = now + bobo_quiet_ms(pose, now);
            } else if (control == PET_TAP) {
                bobo.tap_left = tap_x < WIDTH / 2 + move.x;
                bobo_start(&bobo, &move, BOBO_TAP, 0, now);
            } else if (bobo.deadline && now >= bobo.deadline) {
                /* Count the hold on the final drawing toward its quiet interval. */
                int final_hold = bobo.clip == BOBO_TAP && pose != IDLE_POSE
                                 ? 0 : bobo_frame_ms(bobo.clip, bobo.index);
                draw_bobo = bobo_advance(&bobo, &move, pose, now);
                if (!bobo.deadline)
                    next_idle = now - final_hold + bobo_quiet_ms(pose, now);
            } else if (!bobo.deadline && bobo_pose(pose) != BOBO_NONE && now >= next_idle) {
                bobo_start(&bobo, &move, bobo_gesture(pose, &idle_ear), 0, now);
            } else {
                draw_bobo = 0;
            }
            /* Show state changes before painting the next frame, even during a walk. */
            if (changed || entire)
                paint_region(screen, bits, 0, ROAM_BOTTOM, WIDTH, HEIGHT);
            if (changed || entire || notice_changed) {
                const uint8_t *dialog = bits;
                if (view.notice != RECONNECT_HIDDEN) {
                    const char *name = view.notice == RECONNECT_SEARCHING ? "desk-searching" : "desk-disconnected";
                    if (view.notice == cached_notice || read_pbm(directory, name, reconnect_art) == 0) {
                        cached_notice = view.notice;
                        dialog = reconnect_art;
                    } else {
                        cached_notice = RECONNECT_HIDDEN;
                    }
                }
                if (notice_changed || dialog != bits)
                    paint_region(screen, dialog, RECONNECT_LEFT, RECONNECT_TOP,
                                 RECONNECT_RIGHT, RECONNECT_BOTTOM);
            }
            if (changed && !entire && refresh_region(screen, 0, 0, ROAM_BOTTOM, WIDTH, HEIGHT) < 0)
                return -1;
            if (notice_changed && !changed && !entire &&
                refresh_region(screen, 0, RECONNECT_LEFT, RECONNECT_TOP,
                               RECONNECT_RIGHT, RECONNECT_BOTTOM) < 0)
                return -1;
            if (draw_bobo && paint_bobo(screen, directory, &bobo, &move, bits, entire) < 0)
                return -1;
            if (entire && refresh_region(screen, 0, 0, 0, WIDTH, HEIGHT) < 0)
                return -1;
            continue;
        }
        int show_work = has_work && !pet && pose == WORK_POSE;
        changed |= returning;
        int intro = has_work && !pet && start_work && motion != JUMP &&
                    local_frame(directory, pet, "work-reach", variant_frame) == 0;
        if (changed || intro || showing_work != show_work) {
            move = (struct movement){0};
            use_idle_body = 0;
            idle_index = 0;
            next_idle = milliseconds() + idle_delay();
            const uint8_t *body = intro ? variant_frame : show_work ? work_ready : bits;
            if (changed) {
                paint_region(screen, body, 0, TOOLBAR_BOTTOM, WIDTH, ROAM_BOTTOM);
                paint_region(screen, bits, 0, ROAM_BOTTOM, WIDTH, HEIGHT);
                if (refresh_region(screen, 0, 0, returning ? 0 : TOOLBAR_BOTTOM, WIDTH, HEIGHT) < 0)
                    return -1;
            } else if (paint_motion(screen, body, NO_MOTION, pet, &move, 0) < 0) {
                return -1;
            }
            showing_work = show_work;
        }
        const uint8_t *base = show_work ? work_ready : use_idle_body ? idle_frame : bits;
        if (intro) {
            move.phase = WORK_INTRO;
            move.deadline = milliseconds() + 380;
        } else if (motion == JUMP) {
            if (paint_motion(screen, base, JUMP, pet, &move, 0) < 0)
                return -1;
            move.phase = RESTORE;
            move.deadline = milliseconds() + 450;
        } else if (control == PET_TAP) {
            if (use_idle_body)
                face(&move, pet, tap_x < WIDTH / 2 + move.x);
            if (paint_motion(screen, base, NO_MOTION, pet, &move, use_idle_body) < 0)
                return -1;
            move.phase = PET_NOD;
            move.deadline = milliseconds() + 200;
        } else if (move.deadline && milliseconds() >= move.deadline) {
            if (advance_motion(screen, directory, pet, &move, base, use_idle_body, work_ready) < 0)
                return -1;
            if (!move.deadline)
                next_idle = milliseconds() + idle_delay();
        } else if (!move.deadline && !showing_work && (pose == IDLE_POSE || pose == DONE_POSE) &&
                   milliseconds() >= next_idle) {
            next_idle = milliseconds() + idle_delay();
            if (!use_idle_body && local_frame(directory, pet, "idle-body", idle_frame) < 0)
                continue;
            use_idle_body = 1;
            enum action action = idle_cycle[idle_index];
            idle_index = (idle_index + 1) % (sizeof idle_cycle / sizeof idle_cycle[0]);
            const uint8_t *frame = idle_frame;
            motion = action == IDLE_BLINK ? BLINK : NO_MOTION;
            int duration = 390;
            if (action == WALK) {
                start_walk(&move, pet);
                move.phase = WALK_STEP;
                duration = 250;
            } else {
                move.phase = RESTORE;
                if (action == EAR_TWITCH && local_frame(directory, pet, "ears", variant_frame) == 0)
                    frame = variant_frame;
            }
            if (paint_motion(screen, frame, motion, pet, &move, 1) < 0)
                return -1;
            move.deadline = milliseconds() + duration;
        }
    }
    return 0;
}

static int wait_until_stopped(pid_t pid)
{
    char path[64], text[128];
    snprintf(path, sizeof path, "/proc/%ld/stat", (long)pid);
    for (int i = 0; i < 50 && !stopping; ++i) {
        FILE *file = fopen(path, "r");
        if (!file)
            return -1;
        char *line = fgets(text, sizeof text, file);
        fclose(file);
        char *end = line ? strrchr(line, ')') : NULL;
        if (end && end[1] == ' ' && end[2] == 'T')
            return 0;
        struct timespec delay = {.tv_nsec = 20000000};
        nanosleep(&delay, NULL);
    }
    return -1;
}

static int process_is(pid_t pid, const char *name)
{
    char path[64], comm[32];
    snprintf(path, sizeof path, "/proc/%ld/comm", (long)pid);
    FILE *file = fopen(path, "r");
    if (!file)
        return 0;
    char *line = fgets(comm, sizeof comm, file);
    fclose(file);
    if (!line)
        return 0;
    comm[strcspn(comm, "\n")] = '\0';
    return strcmp(comm, name) == 0;
}

static void snapshot(const struct screen *screen, uint8_t *saved, int restore)
{
    for (size_t y = 0; y < SCREEN_H; ++y) {
        uint8_t *row = screen->map + y * screen->fixed.line_length;
        if (restore)
            memcpy(row, saved + y * SCREEN_W * 4, SCREEN_W * 4);
        else
            memcpy(saved + y * SCREEN_W * 4, row, SCREEN_W * 4);
    }
}

static int supervise(pid_t worker)
{
    int status;
    int64_t terminate_at = 0;
    for (;;) {
        pid_t waited = waitpid(worker, &status, WNOHANG);
        if (waited == worker)
            return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
        if (waited < 0 && errno != EINTR)
            return 1;
        if (stopping && !terminate_at) {
            kill(worker, SIGTERM);
            terminate_at = milliseconds() + 5000;
        } else if (terminate_at && milliseconds() >= terminate_at) {
            kill(worker, SIGKILL);
        }
        const struct timespec delay = {.tv_nsec = 100000000};
        nanosleep(&delay, NULL);
    }
}

int fullscreen(const char *directory, int demo, pid_t nickel, pid_t watchdog)
{
    struct screen screen = {.fd = -1, .map = MAP_FAILED};
    uint8_t *saved = NULL, bits[FRAME_BYTES];
    int lock = open("/tmp/kobo-desk-pet/fullscreen.lock", O_CREAT | O_RDWR | O_CLOEXEC, 0600);
    int touch_fd = -1, keys_fd = -1, result = 1, paused_nickel = 0, paused_watchdog = 0;

    struct sigaction action = {.sa_handler = stop};
    sigemptyset(&action.sa_mask);
    sigaction(SIGTERM, &action, NULL);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGHUP, &action, NULL);

    if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB) < 0) {
        perror("Fullscreen lock unavailable");
        goto done;
    }
    if (open_screen(&screen) < 0 || (touch_fd = open_touch()) < 0 ||
        ioctl(touch_fd, EVIOCGRAB, 1) < 0) {
        perror("Unsupported or unavailable Libra H2O display/touch");
        goto done;
    }
    saved = malloc(SCREEN_W * SCREEN_H * 4);
    if (!saved || local_frame(directory, DEFAULT_PET, demo ? sample[1] : "offline", bits) < 0) {
        fprintf(stderr, "Fullscreen assets or framebuffer backup unavailable.\n");
        goto done;
    }
    keys_fd = open_keys();
    if (keys_fd < 0)
        fprintf(stderr, "Physical exit key unavailable; starting with touchscreen controls.\n");
    if (!process_is(nickel, "nickel") || !process_is(watchdog, "sickel")) {
        fprintf(stderr, "Nickel or its watchdog process is unavailable.\n");
        goto done;
    }

    if (stopping)
        goto done;
    if (kill(watchdog, SIGSTOP) < 0) {
        perror("Cannot pause Kobo watchdog");
        goto done;
    }
    paused_watchdog = 1;
    if (wait_until_stopped(watchdog) < 0) {
        fprintf(stderr, "Kobo watchdog did not pause.\n");
        goto done;
    }
    if (kill(nickel, SIGSTOP) < 0) {
        perror("Cannot pause Nickel");
        goto done;
    }
    paused_nickel = 1;
    if (wait_until_stopped(nickel) < 0) {
        fprintf(stderr, "Nickel did not pause.\n");
        goto done;
    }
    snapshot(&screen, saved, 0);

    /* The supervisor restores Nickel even if the display worker crashes. */
    pid_t worker = fork();
    if (worker == 0) {
        int code = display_loop(&screen, touch_fd, keys_fd, directory, demo, DEFAULT_PET, bits);
        if (code < 0)
            perror("Fullscreen display failed");
        _exit(code != 0);
    }
    if (worker > 0) {
        result = supervise(worker);
        snapshot(&screen, saved, 1);
        if (refresh(&screen, 1) < 0) {
            perror("Cannot refresh restored Kobo screen");
            result = 1;
        }
    } else {
        perror("Cannot start fullscreen worker");
    }

done:
    if (touch_fd >= 0)
        close(touch_fd);
    if (keys_fd >= 0)
        close(keys_fd);
    if (paused_nickel) {
        kill(nickel, SIGCONT);
        const struct timespec delay = {.tv_sec = 1};
        nanosleep(&delay, NULL);
    }
    if (paused_watchdog)
        kill(watchdog, SIGCONT);
    if (screen.map != MAP_FAILED)
        munmap(screen.map, screen.fixed.smem_len);
    if (screen.fd >= 0)
        close(screen.fd);
    if (lock >= 0)
        close(lock);
    free(saved);
    if (result)
        fprintf(stderr, "Fullscreen stopped with errors. See the browser entry for fallback.\n");
    return result;
}
