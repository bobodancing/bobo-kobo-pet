/* Deterministic Libra H2O input, clock, fetch and framebuffer simulation. */
#include <stdint.h>
#include <stddef.h>
#define IMPORT(name) __attribute__((import_module("env"),import_name(#name)))
#define EXPORT(name) __attribute__((export_name(#name)))
IMPORT(asset) int asset(int pet,const char *name,uint8_t *out);
IMPORT(failure) void failure(int line);
IMPORT(refresh_failure) void refresh_failure(int observed,int expected,int at);
#define CHECK(test) do {if (!(test)) {failure(__LINE__); __builtin_trap();}} while(0)
#define fprintf(...) ((void)0)
typedef int sig_atomic_t;
typedef int ssize_t;
static int errno;
enum {EINTR=4, POLLIN=1, POLLOUT=4, POLLERR=8, POLLHUP=16, POLLNVAL=32};
enum {EV_SYN=0, EV_KEY=1, EV_ABS=3, BTN_TOUCH=330, SYN_REPORT=0, SYN_DROPPED=3,
      ABS_MT_SLOT=47, ABS_MT_POSITION_X=53, ABS_MT_POSITION_Y=54, ABS_MT_TRACKING_ID=57};
struct input_event {int type,code,value;};
struct pollfd {int fd;short events,revents;};
static int poll(struct pollfd *readers, unsigned count, int timeout);
static ssize_t read(int fd,void *event,size_t size);
static int exit_key(int fd) {(void)fd;return 1;}
static int getpid(void) {return 123;}
static unsigned rng;
static void srand(unsigned value) {(void)value; rng=1000u^123u;}
static int rand(void) {rng=rng*1103515245u+12345u;return (rng>>16)&32767;}
void *memcpy(void *d0,const void *s0,size_t n) {
    uint8_t *d=d0;const uint8_t *s=s0;
    while (n--) *d++=*s++;
    return d0;
}
void *memset(void *d0,int c,size_t n) {
    uint8_t *d=d0;
    while (n--) *d++=c;
    return d0;
}
static void completion_id(char *dst) {memcpy(dst,"0123456789abcdef",17);}
int memcmp(const void *a0,const void *b0,size_t n) {
    const uint8_t *a=a0,*b=b0;
    for (size_t i=0;i<n;++i) if (a[i]!=b[i]) return a[i]-b[i];
    return 0;
}
static size_t strlen(const char *s) {
    const char *end=s;
    while (*end) ++end;
    return (size_t)(end-s);
}
static int strcmp(const char *a,const char *b) {
    while (*a && *a==*b) {++a;++b;}
    return (uint8_t)*a-(uint8_t)*b;
}
static int strncmp(const char *a,const char *b,size_t limit) {
    while (limit && *a && *a==*b) {++a;++b;--limit;}
    return limit?(uint8_t)*a-(uint8_t)*b:0;
}
static int64_t clock_now;
static int64_t milliseconds(void) {return clock_now;}
#include "types.inc"

struct screen {
    struct {unsigned line_length;} fixed;
    struct {unsigned rotate;} var;
    uint8_t *map;
};
static uint32_t pixels[SCREEN_H][SCREEN_W];
static uint8_t atlas_copy[FRAME_BYTES], room_tiles[FRAME_BYTES], base_bits[FRAME_BYTES];
static uint8_t expected[FRAME_BYTES];
static int english_assets;
enum { FULL=1, DIGITS=2, PROGRESS=4, SCENE=8, WAIT=16, STATUS=32, ACTIONS=64, DESK=128,
       ROOM_NAV=256, CONTEXT=512, MENU=1024 };
static int regions, last_scene, last_pet, reaches, presses, motion_refreshes;
static int market_headers, market_cards[6], market_footers, market_walk_refreshes, market_calls, market_test;
static int detail_calls, detail_test, detail_updates;
static int64_t market_ready_at;
static int64_t bobo_ready_at;
static int bobo_test, bobo_revision;
static int reply_test, reply_refreshes, note_test, note_refreshes;
static int usage_refreshes, dialog_refreshes;
static int reconnect_test, reconnect_retries;
static int refresh_region(const struct screen *screen,int full,unsigned x,unsigned y,unsigned r,unsigned b)
{
    (void)screen; (void)full;
    CHECK(x<r && r<=WIDTH && y<b && b<=HEIGHT);
    if (x==USAGE_LEFT && y==USAGE_TOP && r==USAGE_RIGHT && b==USAGE_BOTTOM) {
        CHECK(!full);
        ++usage_refreshes;
    } else if (x==0 && y==ROAM_BOTTOM && r==WIDTH && b==HEIGHT) {
        ++dialog_refreshes;
        regions|=DESK;
    } else if (x==REPLY_LEFT && y==575 && r==REPLY_RIGHT && b==REPLY_BOTTOM)
        ++reply_refreshes;
    else if ((x==REPLY_LEFT && r==REPLY_RIGHT && y==NOTE_BOX_TOP && b==NOTE_BOX_BOTTOM) ||
             (x==32 && r==600 && y==NOTE_FOOTER_TOP && b==HEIGHT))
        ++note_refreshes;
    else if (y==0 && b==HEIGHT) regions|=FULL;
    else if (y==ROOM_DIGITS_Y) {
        CHECK(x==112 && r==520 && b==ROOM_DIGITS_Y+80); regions|=DIGITS;
    } else if (y==ROOM_PROGRESS_Y) {
        CHECK(x==120 && r==512 && b==ROOM_PROGRESS_Y+32); regions|=PROGRESS;
    } else if (y==ROOM_SCENE_Y && b==ROOM_SCENE_BOTTOM) regions|=SCENE;
    else if (x>=ROOM_MOTION_X && r<=ROOM_MOTION_X+ROOM_MOTION_WIDTH &&
             y>=ROOM_MOTION_Y && b<=ROOM_MOTION_Y+ROOM_MOTION_HEIGHT) {
        CHECK(x%8==0 && r%8==0);
        regions|=SCENE;
        ++motion_refreshes;
    }
    else if (y==ROOM_STATUS_Y && x==176 && r==456 && b==ROOM_STATUS_Y+40) regions|=STATUS;
    else if (y==ROOM_ACTION_Y && x==144 && r==488 && b==ROOM_ACTION_Y+56) regions|=ACTIONS;
    else if (y==24 && x==24 && r==608 && b==96) regions|=ROOM_NAV;
    else if (y==244 && x==144 && r==488 && b==270) regions|=CONTEXT;
    else if (y==318 && x==48 && r==584 && b==374) regions|=MENU;
    else if (y==ROOM_WAIT_Y) {
        CHECK(x==424 && r==600 && b==ROOM_WAIT_Y+44); regions|=WAIT;
    } else if (y==0 && x==0 && r==WIDTH && b==112) ++market_headers;
    else if (detail_test && x==0 && r==WIDTH && ((y==112 && (b==320 || b==800)) ||
             (y==320 && b==712) || (y==712 && b==800) || (y==800 && b==HEIGHT))) {
        CHECK(!full);
        ++detail_updates;
    }
    else if (y==MARKET_FOOTER_Y && r==WIDTH && b==HEIGHT) {
        CHECK(x==MARKET_OFFLINE_X);
        ++market_footers;
    } else if (y==MARKET_FOOTER_Y && b==MARKET_FOOTER_Y+MARKET_WALK_HEIGHT) {
        CHECK(!full && x>=MARKET_WALK_LEFT && r<=MARKET_OFFLINE_X);
        CHECK(r-x==MARKET_WALK_WIDTH || r-x==MARKET_WALK_WIDTH+MARKET_WALK_STRIDE);
        ++market_walk_refreshes;
    }
    else if (y>=120 && y<=576 && (y-120)%228==0 && b==y+210) {
        CHECK((x==24 || x==328) && r==x+280);
        ++market_cards[(y-120)/228*2+(x==328)];
    } else regions|=DESK;
    return 0;
}
static int local_frame(const char *directory,int pet,const char *state,uint8_t *bits)
{
    (void)directory;
    if (!strcmp(state,"work-reach")) ++reaches;
    if (!strcmp(state,"work-press")) ++presses;
    if (!strcmp(state,"idle") || !strcmp(state,"working") || !strcmp(state,"waiting_approval") ||
        !strcmp(state,"done") || !strcmp(state,"offline")) {
        last_pet=pet;
        last_scene=!strcmp(state,"idle")?1:!strcmp(state,"working")?2:
                   !strcmp(state,"waiting_approval")?3:!strcmp(state,"done")?4:5;
    }
    return asset(pet,state,bits);
}
static int has_english_asset(const char *name);
static int read_pbm(const char *directory,const char *name,uint8_t *bits)
{
    (void)directory;
    if (english_assets && has_english_asset(name)) {
        char localized[64];
        size_t length=strlen(name);
        CHECK(length+4<=sizeof localized);
        memcpy(localized,name,length);
        memcpy(localized+length,"-en",4);
        return asset(-1,localized,bits);
    }
    return asset(-1,name,bits);
}
static int read_room_motion(const char *directory,const char *name,int frames,uint8_t *bits)
{
    (void)directory;
    (void)frames;
    return asset(-1,name,bits);
}
static int read_market_walk(const char *directory,uint8_t *bits)
{
    (void)directory;
    return asset(-1,"boboview-walk",bits);
}
static int network_frame(int pet,char etag[ETAG_BYTES],uint8_t *bits,enum pose *pose,char completion[17])
{
    if (bobo_test) {
        *pose=IDLE_POSE;
        return 0;
    }
    if (clock_now>=14000 && clock_now<62000) return -1;
    int scene=clock_now>=1902000 && clock_now<1907000?3:
              clock_now>=13000 && clock_now<14000?3:
              clock_now>=10000 && clock_now<13000?4:
              clock_now>=4000 && clock_now<8000?3:2;
    if (market_test && clock_now>=300000) scene=4;
    const char *name=scene==2?"working":scene==3?"waiting_approval":"done";
    *pose=scene==4?DONE_POSE:scene==3?ATTENTION_POSE:WORK_POSE;
    if (scene==4) completion_id(completion);
    if (*etag && last_scene==scene && last_pet==pet) return 0;
    *etag='t';
    return local_frame("",pet,name,bits)<0?-1:1;
}
static void market_disconnect(struct market *market)
{
    market->fd=-1;
}
static int market_connect(struct market *market,int64_t now)
{
    ++market_calls;
    market->next=now+MARKET_INTERVAL;
    market->due=now+3500;
    market->fd=3;
    market_ready_at=now+(market_calls==6?3000:20);
    return 3;
}
static int detail_connect(struct market *detail,int slot,int64_t now)
{
    CHECK(detail_test && slot==0 && strlen(detail->revision)==64);
    ++detail_calls;
    detail->count=-1;
    detail->next=now+MARKET_INTERVAL;
    detail->due=now+3500;
    detail->fd=3;
    market_ready_at=now+20;
    return 3;
}
static void change_one_card(uint8_t *bits)
{
    bits[150*(WIDTH/8)+40/8]^=0x80;
}
static void make_detail_bitmap(uint8_t *bits,int revision)
{
    CHECK(asset(-1,"boboview-detail-loading",bits)==0);
    bits[150*(WIDTH/8)+40/8]^=0x80;
    bits[760*(WIDTH/8)+40/8]^=0x80;
    if (revision>=2)
        bits[420*(WIDTH/8)+40/8]^=0x80;
    if (revision>=3)
        bits[183*(WIDTH/8)+88/8]^=0x80;
    if (revision>=4)
        bits[498*(WIDTH/8)+88/8]^=0x80;
}
static int market_exchange(struct market *market,int64_t now,const uint8_t **frame)
{
    CHECK(now>=market_ready_at);
    if (market->count==-1) {
        market->pending=detail_calls==2;
        if (detail_calls==1 || detail_calls==4) return -1;
        if (detail_calls==5 || detail_calls==8) return 1;
        make_detail_bitmap((uint8_t *)market->reply,detail_calls>=6?detail_calls-3:detail_calls-1);
        *frame=(const uint8_t *)market->reply;
        return 2;
    }
    if (detail_test) {
        memset(market->revision,'a',64);
        market->revision[64]='\0';
        market->count=1;
    }
    if (market_calls==3) return -1;
    if (market_calls==4) return 1;
    CHECK(asset(-1,"boboview-demo",(uint8_t *)market->reply)==0);
    if (!detail_test && market_calls>=2) change_one_card((uint8_t *)market->reply);
    *frame=(const uint8_t *)market->reply;
    return 2;
}
static int desk_pet, desk_page, desk_note;
static char desk_id[17];
static int desk_connect(struct market *fetch,int pet,const struct reply_page *reply,int page,
                        int show_note,const char etag[ETAG_BYTES],int64_t now)
{
    if (reconnect_test && (now<11000 || (now>=15000 && now<20500)))
        return -1;
    memcpy(desk_id,reply->id,sizeof desk_id);
    memcpy(fetch->etag,etag,strlen(etag)+1);
    desk_pet=pet;
    desk_page=page;
    desk_note=show_note;
    fetch->fd=4;
    fetch->due=now+1800;
    /* The first walk and petting animation stay responsive during an in-flight PBM. */
    bobo_ready_at=now+(bobo_test && now==8700?1600:pet?20:0);
    if (reply_test && now==2000) bobo_ready_at=now+800;
    return fetch->fd;
}
static void make_reply_bitmap(int pet,int page,uint8_t *bits)
{
    CHECK(asset(pet,page?"done":"waiting_approval",bits)==0);
    if (!page) return;
    for (int row=575;row<REPLY_BOTTOM;++row) {
        uint8_t *line=bits+row*(WIDTH/8)+REPLY_LEFT/8;
        memset(line,0,(REPLY_RIGHT-REPLY_LEFT)/8);
        if (row%7==page) line[10+page]=0xf0;
        if (row<REPLY_RAIL_BOTTOM && row%12==page) line[64]=0x08;
    }
}
static void fill_tile(uint8_t *layer,int x,int y,int width,int height,int color);
static void make_note_bitmap(int page,enum note_view note,uint8_t *bits)
{
    make_reply_bitmap(1,page,bits);
    if (note==NOTE_VISIBLE)
        fill_tile(bits,REPLY_LEFT,NOTE_BOX_TOP,REPLY_RIGHT-REPLY_LEFT,NOTE_BOX_BOTTOM-NOTE_BOX_TOP,0);
    if (note!=NO_NOTE) {
        fill_tile(bits,536,480,40,36,note==NOTE_VISIBLE?0x30:0x18);
        if (note==NOTE_VISIBLE)
            fill_tile(bits,56,550,184,16,0xff);
    }
    if (page)
        fill_tile(bits,56,812,72,10,note==NOTE_VISIBLE?0:0xff);
}
static int desk_exchange(struct market *fetch,int64_t now,const uint8_t **frame,enum pose *pose,
                         struct reply_page *reply)
{
    static uint8_t bits[FRAME_BYTES];
    *frame=bits;
    char *etag=fetch->etag, *completion=reply->id;
    CHECK(now>=bobo_ready_at);
    if (reconnect_test) {
        *pose=WORK_POSE;
        if (*etag=='r')
            return 1;
        *etag='r';
        CHECK(local_frame("",desk_pet,"working",bits)==0);
        return 2;
    }
    if (note_test) {
        if (now>=1900 && now<1950) return -1;
        if (now>=4500 && now<7000) {
            *pose=ATTENTION_POSE;
            make_note_bitmap(0,NO_NOTE,bits);
            *etag='w';
            return 2;
        }
        *pose=DONE_POSE;
        completion_id(reply->id);
        reply->id[0]=now>=7000?'1':'0';
        int same_event=!strcmp(reply->id,desk_id);
        reply->top=575;
        reply->count=3;
        reply->page=same_event && desk_page?desk_page:1;
        reply->note=now>=9600?NO_NOTE:same_event && desk_note?NOTE_VISIBLE:NOTE_AVAILABLE;
        char tag='a'+(reply->id[0]-'0')*12+reply->page+reply->note*3;
        if (*etag==tag) return 1;
        *etag=tag;
        make_note_bitmap(reply->page,reply->note,bits);
        return 2;
    }
    if (reply_test) {
        if ((now>=1900 && now<1970) || (now>=5570 && now<32500)) return -1;
        if (now>=32500 && now<35500) {
            *pose=ATTENTION_POSE;
            last_scene=3;
            make_reply_bitmap(desk_pet,0,bits);
            return 2;
        }
        *pose=DONE_POSE;
        last_scene=4;
        completion_id(reply->id);
        reply->id[0]=now>=35500?'2':now>=5100?'1':'0';
        reply->top=575;
        reply->count=3;
        reply->page=(!strcmp(reply->id,desk_id) && desk_page)?desk_page:1;
        if (now>=4500 && now<5100) CHECK(reply->page==2);
        char tag='a'+(reply->id[0]-'0')*3+reply->page;
        if (*etag==tag) return 1;
        *etag=tag;
        make_reply_bitmap(desk_pet,reply->page,bits);
        return 2;
    }
    if (!bobo_test) {
        int result=network_frame(desk_pet,etag,bits,pose,completion);
        return result<0?-1:result+1;
    }
    int revision=now>=46000?8:now>=41000?9:now>=36000?8:now>=33000?7:
                 now>=28000?6:now>=26000?5:now>=23000?4:now>=21000?3:now>=18500?2:1;
    if (*etag && revision==bobo_revision) return 1;
    *etag='t';
    bobo_revision=revision;
    *pose=revision>=8?DONE_POSE:revision==2 || revision==6?ATTENTION_POSE:
          revision<=3?IDLE_POSE:WORK_POSE;
    if (revision>=8) {
        completion_id(completion);
        if (revision==9) completion[0]='1';
    }
    const char *name=*pose==DONE_POSE?"done":*pose==ATTENTION_POSE?"waiting_approval":
                     *pose==IDLE_POSE?"idle":"working";
    CHECK(local_frame("",1,name,bits)==0);
    if (revision==5)
        fill_tile(bits,248,484,160,8,0xff);
    return 2; /* The ID can change with identical visible text. */
}
#include "paint.inc"
#include "touch.inc"
static void kobo_reconnect_retry(void) { ++reconnect_retries; }
static int kobo_reconnect_active(void) { return reconnect_test; }
#include "loop.inc"

static void check_rect_pixels(const uint8_t *bits,int left,int top,int right,int bottom)
{
    for (int y=top;y<bottom;++y)
        for (int x=left;x<right;++x) {
            uint8_t pixel=bits[y*(WIDTH/8)+x/8]&(128u>>(x%8));
            if (bobo_test && pixels[2*y][2*x]!=(pixel?0xff000000u:0xffffffffu))
                failure((int)(20000000+clock_now*1000+y));
            if (pixels[2*y][2*x]!=(pixel?0xff000000u:0xffffffffu))
                failure((int)(80000000+clock_now*100+y/10));
        }
}

static void check_pixels(const uint8_t *bits,int top,int bottom)
{
    check_rect_pixels(bits,0,top,WIDTH,bottom);
}

static void check_desk(void)
{
    check_pixels(atlas_copy,0,TOOLBAR_BOTTOM);
}

/* Validate the composed picture using assets, independent of the dirty regions. */
static void check_room(const char *scene,int strip,int minutes,int progress,int wait,int motion_frame,
                       int round,enum preset preset,int choosing)
{
    CHECK(asset(-1,motion_frame>=0?"room-bobo-study":scene,expected)==0);
    if (motion_frame>=0) {
        static uint8_t animation[ROOM_MOTION_BYTES];
        CHECK(asset(-1,scene,animation)==0);
        for (int y=0;y<ROOM_MOTION_HEIGHT;++y)
            memcpy(expected+(ROOM_MOTION_Y+y)*(WIDTH/8)+ROOM_MOTION_X/8,
                   animation+motion_frame*ROOM_MOTION_FRAME_BYTES+y*ROOM_MOTION_ROW,ROOM_MOTION_ROW);
    }
    fill_tile(expected,24,24,584,72,0);
    copy_tile(expected,room_tiles,32,26,320,400,144,51);
    copy_tile(expected,room_tiles,176,31,0,0,280,40);
    fill_tile(expected,40,92,552,2,0xff);
    if (strip==0)
        copy_tile(expected,room_tiles,464,26,464,400,120,51);
    int done=strip==3 || strip==6 || strip==7 || strip==10;
    if (!done && strip)
        copy_tile(expected,room_tiles,176,104,0,strip*40,280,40);
    static const int actions[]={0,1,2,3,1,2,5,4,1,2,6};
    CHECK(strip>=0 && strip<(int)(sizeof actions/sizeof *actions));
    copy_tile(expected,room_tiles,144,714,288,actions[strip]*56,344,56);
    fill_tile(expected,112,162,408,80,0);
    if (done) {
        fill_tile(expected,120,162,392,80,0xff);
        fill_tile(expected,112,166,408,72,0xff);
        copy_tile(expected,room_tiles,176,182,0,strip*40,280,40);
    } else {
    if (minutes>=10)
        copy_tile(expected,room_tiles,232,162,minutes/10*56,760,56,80);
    copy_tile(expected,room_tiles,minutes>=10?288:264,162,minutes%10*56,760,56,80);
    copy_tile(expected,room_tiles,minutes>=10?352:328,190,336,456,104,52);
    }
    copy_tile(expected,room_tiles,strip==0?312:232,244,0,448+28*round,160,26);
    if (strip==0)
        copy_tile(expected,room_tiles,152,244,0,560+28*preset,160,26);
    fill_tile(expected,120,270,392,32,0);
    if (strip!=0) for (int index=0;index<5;++index) {
        if (done)
            fill_tile(expected,120+index*80,270,72,26,0xff);
        else
            fill_tile(expected,184+index*56,index<progress?280:282,40,index<progress?6:2,0xff);
    }
    if (choosing) {
        static const enum preset order[]={SHORT,CLASSIC,LONG};
        for (int i=0; i<3; ++i)
            copy_tile(expected,room_tiles,48+184*i,318,48+184*i,preset==order[i]?704:648,168,56);
    }
    if (wait)
        copy_tile(expected,room_tiles,424,788,456,456,176,44);
    const char *pulse = strip == 1 && motion_frame < 0 && !strcmp(scene,"room-bobo-study") ?
                        "room-bobo-focus" : (strip == 4 || strip == 8) && motion_frame == 9 ? "room-bobo-break" : NULL;
    if (pulse) {
        int first = strip == 1 ? 11 : 9;
        static uint8_t animation[ROOM_MOTION_BYTES];
        CHECK(asset(-1,pulse,animation)==0);
        int matched=0;
        for (int frame=first; frame<first+3; ++frame) {
            int valid=1;
            const uint8_t *bits=animation+frame*ROOM_MOTION_FRAME_BYTES;
            for (int y=0; y<ROOM_MOTION_HEIGHT && valid; ++y)
                for (int x=0; x<ROOM_MOTION_WIDTH; ++x) {
                    int ink=bits[y*ROOM_MOTION_ROW+x/8]&(128u>>(x%8));
                    if (pixels[2*(ROOM_MOTION_Y+y)][2*(ROOM_MOTION_X+x)]!=(ink?0xff000000u:0xffffffffu)) {
                        valid=0;
                        break;
                    }
                }
            if (valid) {
                for (int y=0;y<ROOM_MOTION_HEIGHT;++y)
                    memcpy(expected+(ROOM_MOTION_Y+y)*(WIDTH/8)+ROOM_MOTION_X/8,
                           bits+y*ROOM_MOTION_ROW,ROOM_MOTION_ROW);
                matched=1;
                break;
            }
        }
        CHECK(matched);
    }
    check_pixels(expected,0,HEIGHT);
}

struct action_event {
    int64_t at;
    int x,y,pan,scene,pet,strip,minutes,progress,wait,region_mask;
    const char *body, *dialog;
    int sprite;
    int end_x,end_y;
    int walk_x,walk_frame,walk_direction,walk_refreshes;
    int round, choosing;
    enum preset preset;
};
#define TAP(t,xx,yy) {.at=t,.x=xx,.y=yy}
#define DESK_VIEW(t,panel,state,which,upper,lower) {t,-1,0,panel,state,which,0,0,0,0,-1,upper,lower}
#define ROOM_VIEW(t,s,m,p,w,b,dirty) {t,-1,0,ROOM,0,0,s,m,p,w,dirty,b,NULL}
#define ROOM_MOTION_VIEW(t,s,m,p,w,b,f,dirty) {t,-1,0,ROOM,0,0,s,m,p,w,dirty,b,NULL,f+1}
#define RHYTHM_VIEW(t,s,m,p,r,c,n,b,f,dirty) \
    {.at=t,.x=-1,.pan=ROOM,.strip=s,.minutes=m,.progress=p,.round=r,.preset=c,.choosing=n,.body=b,.sprite=(f)+1,.region_mask=dirty}
#define BOBO_VIEW(t,state,clip,frame,offset,mirror,hide,lower) \
    {t,-1,0,CLOSED,state,1,frame,offset,mirror,hide,-1,"bobo-motion-" clip,lower,1}
#define REPLY_VIEW(t,page,refreshes) \
    {.at=t,.x=-1,.pan=CLOSED,.pet=1,.strip=page,.minutes=refreshes,.region_mask=-1,.sprite=2}
#define NOTE_VIEW(t,page,view,refreshes) \
    {.at=t,.x=-1,.pan=CLOSED,.pet=1,.strip=page,.minutes=refreshes,.wait=view,.region_mask=-1,.sprite=3}
#define SWIPE(t,xx,yy,ex,ey) {.at=t,.x=xx,.y=yy,.end_x=ex,.end_y=ey}
static const struct action_event reconnect_events[] = {
    {.at=1120,.x=-1,.body="desk-searching",.region_mask=-1,.sprite=1},
    {.at=1300,.x=-1,.body="desk-searching",.region_mask=-1,.sprite=2},
    {.at=1800,.x=-1,.body="desk-searching",.region_mask=-1,.sprite=4},
    {.at=3000,.x=-1,.body="desk-searching",.region_mask=-1,.sprite=8},
    {.at=4100,.x=-1,.body="desk-searching",.region_mask=-1,.sprite=10},
    {.at=8000,.x=-1,.body="desk-searching",.region_mask=0,.sprite=10},
    {.at=9020,.x=-1,.body="desk-disconnected",.region_mask=-1,.sprite=10},
    {.at=9030,.x=-1,.body="desk-disconnected",.region_mask=0,.sprite=10},
    TAP(9040,145,714),
    {.at=9080,.x=-1,.body="desk-searching",.region_mask=-1,.sprite=1},
    {.at=11800,.x=-1,.pet=1,.body="working",.region_mask=-1,.sprite=1},
    {.at=16700,.x=-1,.body="desk-searching",.region_mask=-1,.sprite=1},
    {.at=21800,.x=-1,.pet=1,.body="working",.region_mask=-1,.sprite=10},
    TAP(21900,548,50),
};
static const struct action_event live[] = {
    TAP(1200,61,50),
    ROOM_VIEW(1240,0,25,0,0,"room-bobo-ready",FULL|DESK),TAP(1300,250,741),
    ROOM_MOTION_VIEW(1310,1,25,0,0,"room-bobo-focus",0,STATUS|ACTIONS|ROOM_NAV|CONTEXT|PROGRESS),
    ROOM_MOTION_VIEW(1530,1,25,0,0,"room-bobo-focus",1,SCENE),
    ROOM_MOTION_VIEW(1760,1,25,0,0,"room-bobo-focus",2,SCENE),
    ROOM_MOTION_VIEW(1990,1,25,0,0,"room-bobo-focus",3,SCENE),
    ROOM_MOTION_VIEW(2230,1,25,0,0,"room-bobo-focus",4,SCENE),
    ROOM_MOTION_VIEW(2480,1,25,0,0,"room-bobo-focus",5,SCENE),
    ROOM_MOTION_VIEW(2730,1,25,0,0,"room-bobo-focus",6,SCENE),
    ROOM_MOTION_VIEW(2970,1,25,0,0,"room-bobo-focus",7,SCENE),
    ROOM_MOTION_VIEW(3230,1,25,0,0,"room-bobo-focus",8,SCENE),
    ROOM_MOTION_VIEW(3630,1,25,0,0,"room-bobo-focus",9,SCENE),
    ROOM_MOTION_VIEW(3910,1,25,0,0,"room-bobo-focus",10,SCENE),
    ROOM_MOTION_VIEW(4170,1,25,0,0,"room-bobo-focus",11,SCENE),
    ROOM_VIEW(5500,1,25,0,0,"room-bobo-study",0),
    ROOM_VIEW(6500,1,25,0,1,"room-bobo-study",WAIT),
    ROOM_VIEW(9000,1,25,0,0,"room-bobo-study",WAIT),
    ROOM_VIEW(11500,1,25,0,0,"room-bobo-study",0),
    TAP(11600,92,50),DESK_VIEW(11700,CLOSED,4,1,NULL,"done"),
    TAP(11900,61,50),
    ROOM_VIEW(13000,1,25,0,0,"room-bobo-study",-1),
    ROOM_VIEW(13800,1,25,0,1,"room-bobo-study",WAIT),
    ROOM_VIEW(43000,1,25,0,1,"room-bobo-study",0),
    ROOM_VIEW(62000,1,24,0,1,"room-bobo-study",DIGITS),
    ROOM_VIEW(66000,1,24,0,0,"room-bobo-study",WAIT),
    ROOM_VIEW(300900,1,21,0,0,"room-bobo-study",DIGITS),
    ROOM_VIEW(302000,1,20,1,0,"room-bobo-study",DIGITS|PROGRESS),
    TAP(303100,250,741),ROOM_VIEW(303200,2,20,1,0,"room-bobo-study",STATUS|ACTIONS),
    TAP(304100,92,50),DESK_VIEW(304200,CLOSED,2,1,NULL,"working"),
    TAP(306100,61,50),
    ROOM_VIEW(306200,2,20,1,0,"room-bobo-study",-1),
    ROOM_VIEW(703000,2,20,1,0,"room-bobo-study",0),
    TAP(703100,250,741),ROOM_VIEW(703300,1,20,1,0,"room-bobo-study",STATUS|ACTIONS),
    ROOM_VIEW(1001900,1,15,2,0,"room-bobo-study",DIGITS|PROGRESS),
    ROOM_VIEW(1901200,1,1,4,0,"room-bobo-study",DIGITS|PROGRESS),
    ROOM_MOTION_VIEW(1901310,3,0,5,0,"room-bobo-finish",0,DIGITS|PROGRESS|STATUS|ACTIONS),
    ROOM_MOTION_VIEW(1901570,3,0,5,0,"room-bobo-finish",1,SCENE),
    ROOM_MOTION_VIEW(1901830,3,0,5,0,"room-bobo-finish",2,SCENE),
    ROOM_MOTION_VIEW(1902090,3,0,5,0,"room-bobo-finish",3,SCENE),
    ROOM_MOTION_VIEW(1902350,3,0,5,0,"room-bobo-finish",4,SCENE),
    ROOM_MOTION_VIEW(1902610,3,0,5,0,"room-bobo-finish",5,SCENE),
    ROOM_MOTION_VIEW(1902870,3,0,5,0,"room-bobo-finish",6,SCENE),
    ROOM_MOTION_VIEW(1903130,3,0,5,0,"room-bobo-finish",7,SCENE),
    ROOM_MOTION_VIEW(1903390,3,0,5,0,"room-bobo-finish",8,SCENE),
    ROOM_MOTION_VIEW(1903560,3,0,5,1,"room-bobo-finish",8,WAIT),
    ROOM_MOTION_VIEW(1903650,3,0,5,1,"room-bobo-finish",9,SCENE),
    ROOM_MOTION_VIEW(1903900,3,0,5,1,"room-bobo-finish",9,0),
    TAP(1904000,250,741),
    ROOM_MOTION_VIEW(1904010,4,5,5,1,"room-bobo-break",0,STATUS|ACTIONS|DIGITS|PROGRESS),
    ROOM_MOTION_VIEW(1904270,4,5,5,1,"room-bobo-break",1,SCENE),
    ROOM_MOTION_VIEW(1904530,4,5,5,1,"room-bobo-break",2,SCENE),
    ROOM_MOTION_VIEW(1904790,4,5,5,1,"room-bobo-break",3,SCENE),
    ROOM_MOTION_VIEW(1905050,4,5,5,1,"room-bobo-break",4,SCENE),
    ROOM_MOTION_VIEW(1905310,4,5,5,1,"room-bobo-break",5,SCENE),
    ROOM_MOTION_VIEW(1905570,4,5,5,1,"room-bobo-break",6,SCENE),
    ROOM_MOTION_VIEW(1905830,4,5,5,1,"room-bobo-break",7,SCENE),
    ROOM_MOTION_VIEW(1906090,4,5,5,1,"room-bobo-break",8,SCENE),
    ROOM_MOTION_VIEW(1906350,4,5,5,1,"room-bobo-break",9,SCENE),
    TAP(1906450,92,50),TAP(1906640,61,50),
    ROOM_MOTION_VIEW(1906700,4,5,5,1,"room-bobo-break",9,FULL),
    ROOM_MOTION_VIEW(2203900,4,1,5,0,"room-bobo-break",9,DIGITS|WAIT),
    ROOM_MOTION_VIEW(2204200,6,0,5,0,"room-bobo-wake",0,-1),
    TAP(2205000,250,741),
    RHYTHM_VIEW(2205100,1,25,0,1,CLASSIC,0,"room-bobo-focus",0,SCENE|STATUS|ACTIONS|DIGITS|PROGRESS|CONTEXT),
    RHYTHM_VIEW(2205510,1,25,0,1,CLASSIC,0,"room-bobo-focus",2,SCENE),
    RHYTHM_VIEW(2205830,1,25,0,1,CLASSIC,0,"room-bobo-focus",3,SCENE),
    RHYTHM_VIEW(2206170,1,25,0,1,CLASSIC,0,"room-bobo-focus",4,SCENE),
    RHYTHM_VIEW(2206520,1,25,0,1,CLASSIC,0,"room-bobo-focus",6,SCENE),
    TAP(2206600,440,741),RHYTHM_VIEW(2206750,0,25,0,1,CLASSIC,0,"room-bobo-ready",-1,SCENE|STATUS|ACTIONS|ROOM_NAV|CONTEXT|PROGRESS),
    TAP(2206900,250,741),
    RHYTHM_VIEW(3706940,3,0,5,1,CLASSIC,0,"room-bobo-finish",0,-1),
    TAP(3707000,250,741),
    RHYTHM_VIEW(3707050,4,5,5,1,CLASSIC,0,"room-bobo-break",0,SCENE|STATUS|ACTIONS|DIGITS|PROGRESS),
    TAP(3707100,92,50),TAP(3707250,61,50),
    RHYTHM_VIEW(3707300,4,5,5,1,CLASSIC,0,"room-bobo-break",9,FULL),
    TAP(3707390,92,50),TAP(3707500,550,50)
};
static const struct action_event demo_events[] = {
    TAP(1100,97,50),TAP(1200,170,110),TAP(1300,510,110),
    DESK_VIEW(1350,CLOSED,2,1,NULL,"working"),
    TAP(1500,80,797),DESK_VIEW(1550,CLOSED,1,1,NULL,"idle"),
    TAP(1800,210,797),DESK_VIEW(1850,CLOSED,2,1,NULL,"working"),
    TAP(1900,350,797),DESK_VIEW(1950,CLOSED,3,1,NULL,"waiting_approval"),
    TAP(2000,500,797),DESK_VIEW(2550,CLOSED,4,1,NULL,"done"),
    TAP(2650,61,50),TAP(2700,250,741),
    ROOM_MOTION_VIEW(2750,1,25,0,0,"room-bobo-focus",0,-1),
    TAP(2800,92,50),DESK_VIEW(2950,CLOSED,4,1,NULL,"done"),
    TAP(3100,550,50)
};
static const struct action_event work_events[] = {
    TAP(1100,80,797),TAP(1300,210,797),
    DESK_VIEW(1400,CLOSED,2,0,"work-reach","working"),
    DESK_VIEW(1750,CLOSED,2,0,"work-pull","working"),
    DESK_VIEW(2050,CLOSED,2,0,"work-press","working"),
    DESK_VIEW(2350,CLOSED,2,0,"work-ready","working"),
    DESK_VIEW(2650,CLOSED,2,0,"work-press","working"),
    DESK_VIEW(2950,CLOSED,2,0,"work-ready","working"),
    TAP(3000,550,50)
};

static const struct action_event default_pet_events[] = {
    DESK_VIEW(1050,CLOSED,2,1,"working","working"),
    TAP(1100,97,50),TAP(1200,316,110),
    DESK_VIEW(1250,CLOSED,2,1,"working","working"),
    TAP(1300,61,50),ROOM_VIEW(1350,0,25,0,0,"room-bobo-ready",FULL),
    TAP(1400,92,50),BOBO_VIEW(1450,2,"work",9,0,0,0,"working"),TAP(1500,550,50)
};
static const struct action_event rhythm_events[] = {
    TAP(1200,61,50),RHYTHM_VIEW(1240,0,25,0,0,CLASSIC,0,"room-bobo-ready",-1,FULL),
    TAP(1300,520,50),RHYTHM_VIEW(1350,0,25,0,0,CLASSIC,1,"room-bobo-ready",-1,MENU),
    TAP(1400,314,390),RHYTHM_VIEW(1450,0,25,0,0,CLASSIC,0,"room-bobo-ready",-1,MENU),
    TAP(1500,520,50),TAP(1550,500,345),
    RHYTHM_VIEW(1600,0,50,0,0,LONG,0,"room-bobo-ready",-1,MENU|DIGITS|CONTEXT),
    TAP(1650,250,741),RHYTHM_VIEW(1660,1,50,0,0,LONG,0,"room-bobo-focus",0,STATUS|ACTIONS|ROOM_NAV|CONTEXT|PROGRESS),
    TAP(1750,440,741),RHYTHM_VIEW(1800,0,50,0,0,LONG,0,"room-bobo-ready",-1,STATUS|ACTIONS|ROOM_NAV|CONTEXT|PROGRESS|SCENE),
    TAP(1850,520,50),TAP(1900,100,345),
    RHYTHM_VIEW(1950,0,15,0,0,SHORT,0,"room-bobo-ready",-1,MENU|DIGITS|CONTEXT),
    TAP(2100,250,741),RHYTHM_VIEW(182120,1,12,1,0,SHORT,0,"room-bobo-study",-1,-1),
    RHYTHM_VIEW(902120,3,0,5,0,SHORT,0,"room-bobo-finish",0,-1),
    RHYTHM_VIEW(905000,3,0,5,0,SHORT,0,"room-bobo-finish",9,-1),
    RHYTHM_VIEW(927160,3,0,5,0,SHORT,0,"room-bobo-finish",10,SCENE),
    RHYTHM_VIEW(927420,3,0,5,0,SHORT,0,"room-bobo-finish",11,SCENE),
    RHYTHM_VIEW(927680,3,0,5,0,SHORT,0,"room-bobo-finish",9,SCENE),
    TAP(932200,250,741),RHYTHM_VIEW(932220,4,3,5,0,SHORT,0,"room-bobo-break",0,-1),
    RHYTHM_VIEW(1112220,6,0,5,0,SHORT,0,"room-bobo-wake",0,-1),
    TAP(1112300,250,741),
    RHYTHM_VIEW(1112320,1,15,0,1,SHORT,0,"room-bobo-focus",0,-1),
    TAP(2012400,250,741),TAP(2192500,250,741),
    RHYTHM_VIEW(2192520,1,15,0,2,SHORT,0,"room-bobo-focus",0,-1),
    TAP(3092600,250,741),TAP(3272700,250,741),
    RHYTHM_VIEW(3272720,1,15,0,3,SHORT,0,"room-bobo-focus",0,-1),
    RHYTHM_VIEW(4172720,7,0,5,3,SHORT,0,"room-bobo-finish",0,-1),
    TAP(4172800,250,741),RHYTHM_VIEW(4172820,8,15,5,3,SHORT,0,"room-bobo-break",0,-1),
    RHYTHM_VIEW(5072820,10,0,5,3,SHORT,0,"room-bobo-wake",0,-1),
    RHYTHM_VIEW(5075180,10,0,5,3,SHORT,0,"room-bobo-wake",9,-1),
    RHYTHM_VIEW(5097860,10,0,5,3,SHORT,0,"room-bobo-wake",10,SCENE),
    RHYTHM_VIEW(5098120,10,0,5,3,SHORT,0,"room-bobo-wake",11,SCENE),
    RHYTHM_VIEW(5098380,10,0,5,3,SHORT,0,"room-bobo-wake",9,SCENE),
    RHYTHM_VIEW(5123000,10,0,5,3,SHORT,0,"room-bobo-wake",9,0),
    TAP(5123900,250,741),RHYTHM_VIEW(5123920,1,15,0,0,SHORT,0,"room-bobo-focus",0,-1),
    TAP(5124000,440,741),
    RHYTHM_VIEW(5124040,0,15,0,0,SHORT,0,"room-bobo-ready",-1,SCENE|STATUS|ACTIONS|ROOM_NAV|CONTEXT|PROGRESS),
    TAP(5124100,520,50),RHYTHM_VIEW(5124140,0,15,0,0,SHORT,1,"room-bobo-ready",-1,MENU),
    TAP(5124200,92,50),TAP(5124300,61,50),
    RHYTHM_VIEW(5124350,0,15,0,0,SHORT,0,"room-bobo-ready",-1,FULL),
    TAP(5124400,250,741),TAP(5124500,92,50),
    TAP(6050000,61,50),
    RHYTHM_VIEW(6050050,3,0,5,0,SHORT,0,"room-bobo-finish",9,-1),
    RHYTHM_VIEW(6076050,3,0,5,0,SHORT,0,"room-bobo-finish",9,0),
    TAP(6076100,92,50),TAP(6076200,550,50)
};
#define MARKET_VIEW(t,asset,edited,offline,cards,footer) {t,-1,0,MARKET,0,0,edited,footer,cards,offline,-1,asset,NULL}
#define MARKET_WALK_VIEW(t,img,edited,cards,xx,frame,direction,refreshes) \
    {.at=t,.x=-1,.pan=MARKET,.strip=edited,.progress=cards,.region_mask=-1,.body=img, \
     .walk_x=xx,.walk_frame=frame,.walk_direction=direction,.walk_refreshes=refreshes}
static const struct action_event market_events[] = {
    TAP(1200,61,50),TAP(1300,250,741),
    ROOM_MOTION_VIEW(2450,1,25,0,0,"room-bobo-focus",4,-1),
    TAP(2600,92,50),TAP(2800,134,50),
    MARKET_VIEW(2810,"boboview-empty",0,0,0,0),
    MARKET_VIEW(2890,"boboview-demo",0,0,6,1),
    MARKET_WALK_VIEW(62790,"boboview-demo",0,0,232,2,1,-1),
    MARKET_WALK_VIEW(63100,"boboview-demo",1,1,240,3,1,1),
    MARKET_VIEW(123000,"boboview-demo",1,1,0,1),
    MARKET_VIEW(183000,"boboview-demo",1,0,0,1),
    MARKET_VIEW(243000,"boboview-demo",1,0,0,0),
    TAP(302900,530,52),DESK_VIEW(304000,CLOSED,4,1,NULL,"done"),
    TAP(304200,61,50),
    ROOM_VIEW(304300,1,20,1,0,"room-bobo-study",-1),
    TAP(304400,92,50),TAP(304500,550,50)
};
#define DETAIL_VIEW(t,s,offline,updates,dirty) \
    {.at=t,.x=-1,.pan=MARKET_DETAIL,.strip=s,.wait=offline,.progress=updates,.region_mask=dirty}
static const struct action_event detail_events[] = {
    TAP(1200,134,50),MARKET_VIEW(1240,"boboview-demo",0,0,6,1),
    TAP(1300,450,170),MARKET_VIEW(1325,"boboview-demo",0,0,0,0),
    TAP(1350,170,170),DETAIL_VIEW(1360,0,0,0,FULL),
    DETAIL_VIEW(1400,0,1,1,0),
    DETAIL_VIEW(9450,1,0,3,0),
    DETAIL_VIEW(11250,2,0,1,0),
    DETAIL_VIEW(71260,2,1,0,0),
    DETAIL_VIEW(79300,2,0,0,0),
    DETAIL_VIEW(139300,3,0,1,0),
    DETAIL_VIEW(199300,4,0,1,0),
    DETAIL_VIEW(259300,4,0,0,0),
    TAP(259400,530,52),MARKET_VIEW(259460,"boboview-demo",0,0,0,0),
    TAP(259500,530,52),TAP(259600,550,50)
};
static const struct action_event market_demo_events[] = {
    TAP(1200,134,50),MARKET_WALK_VIEW(1250,"boboview-demo",0,0,24,0,-1,0),
    TAP(1300,300,560),MARKET_VIEW(1350,"boboview-demo",0,0,0,0),
    MARKET_WALK_VIEW(3015,"boboview-demo",0,0,32,1,1,1),
    MARKET_WALK_VIEW(3350,"boboview-demo",0,0,40,2,1,1),
    MARKET_WALK_VIEW(4860,"boboview-demo",0,0,72,0,1,5),
    MARKET_WALK_VIEW(6790,"boboview-demo",0,0,72,0,1,0),
    MARKET_WALK_VIEW(6810,"boboview-demo",0,0,80,1,1,1),
    MARKET_WALK_VIEW(28350,"boboview-demo",0,0,216,1,-1,37),
    MARKET_WALK_VIEW(31540,"boboview-demo",0,0,176,0,-1,6),
    TAP(31600,530,52),BOBO_VIEW(31650,2,"work",9,0,0,0,"working"),
    TAP(31700,550,50)
};

static const struct action_event reply_events[] = {
    REPLY_VIEW(1200,1,0),SWIPE(1300,180,588,180,657),REPLY_VIEW(1350,1,0),
    SWIPE(1400,180,745,180,669),REPLY_VIEW(1450,2,1),
    TAP(1500,560,743),REPLY_VIEW(1550,3,1),TAP(1600,560,743),REPLY_VIEW(1650,3,0),
    SWIPE(1700,180,588,180,657),REPLY_VIEW(1750,2,1),
    TAP(1800,560,596),REPLY_VIEW(1850,1,1),
    SWIPE(1900,180,655,180,586),REPLY_VIEW(1950,1,0),
    SWIPE(2000,180,655,180,300),REPLY_VIEW(2050,1,0),REPLY_VIEW(2850,2,1),
    REPLY_VIEW(5000,2,0),SWIPE(5100,180,655,180,590),
    REPLY_VIEW(5130,2,0),REPLY_VIEW(5160,1,0),
    SWIPE(5250,280,240,92,50),REPLY_VIEW(5300,1,0),
    SWIPE(5400,180,655,180,590),REPLY_VIEW(5450,2,1),
    TAP(5600,561,670),REPLY_VIEW(5700,2,0),REPLY_VIEW(32000,2,0),
    REPLY_VIEW(33200,0,0),REPLY_VIEW(35700,1,0),TAP(35800,550,50)
};

static const struct action_event note_events[] = {
    NOTE_VIEW(1200,1,NOTE_AVAILABLE,0),SWIPE(1300,180,745,180,669),NOTE_VIEW(1350,2,NOTE_AVAILABLE,0),
    TAP(1400,61,50),TAP(1450,554,498),TAP(1500,92,50),
    SWIPE(1550,555,500,554,650),NOTE_VIEW(1600,2,NOTE_AVAILABLE,0),
    TAP(1650,580,523),NOTE_VIEW(1700,2,NOTE_VISIBLE,2),
    SWIPE(1750,180,588,180,657),TAP(1800,560,743),NOTE_VIEW(1850,2,NOTE_VISIBLE,0),
    TAP(1900,555,500),NOTE_VIEW(1950,2,NOTE_VISIBLE,0),
    TAP(2000,555,500),NOTE_VIEW(2050,2,NOTE_AVAILABLE,2),
    TAP(2100,555,500),NOTE_VIEW(2150,2,NOTE_VISIBLE,2),
    NOTE_VIEW(4650,0,NO_NOTE,0),NOTE_VIEW(7150,1,NOTE_AVAILABLE,0),
    TAP(7200,555,500),NOTE_VIEW(7250,1,NOTE_VISIBLE,2),
    NOTE_VIEW(9750,1,NO_NOTE,2),TAP(9850,555,500),NOTE_VIEW(9900,1,NO_NOTE,0),
    TAP(9950,550,50)
};

static const struct action_event bobo_events[] = {
    BOBO_VIEW(1250,1,"roam",9,0,0,0,"idle"),
    BOBO_VIEW(6730,1,"roam",1,8,1,0,"idle"),TAP(6780,355,269),
    BOBO_VIEW(6820,1,"tap",0,8,1,0,"idle"),BOBO_VIEW(7640,1,"tap",3,8,1,0,"idle"),
    BOBO_VIEW(9630,1,"tap",9,8,1,0,"idle"),
    BOBO_VIEW(18675,1,"roam",9,8,1,0,"idle"),
    BOBO_VIEW(18740,3,"wait",4,8,1,1,"waiting_approval"),
    BOBO_VIEW(20440,3,"wait",9,8,1,1,"waiting_approval"),
    BOBO_VIEW(21300,1,"roam",9,8,1,0,"idle"),
    BOBO_VIEW(23770,2,"work",0,8,1,0,"working"),
    BOBO_VIEW(24650,2,"work",3,8,1,0,"working"),
    BOBO_VIEW(26270,2,"work",9,8,1,0,"working"),
    BOBO_VIEW(27750,2,"work",9,8,1,0,"working"),
    BOBO_VIEW(28750,3,"wait",0,8,1,0,"waiting_approval"),
    BOBO_VIEW(31800,3,"wait",9,8,1,0,"waiting_approval"),
    BOBO_VIEW(33750,2,"work",9,8,1,0,"working"),
    BOBO_VIEW(36260,4,"done",0,8,1,0,"done"),
    BOBO_VIEW(37580,4,"done",5,8,1,0,"done"),
    BOBO_VIEW(38780,4,"done",8,8,1,0,"done"),
    BOBO_VIEW(39700,4,"done",9,8,1,0,"done"),
    BOBO_VIEW(41270,4,"done",0,8,1,0,"done"),
    BOBO_VIEW(44500,4,"done",9,8,1,0,"done"),
    BOBO_VIEW(46300,4,"done",9,8,1,0,"done"),
    TAP(46600,61,50),
    ROOM_VIEW(46630,0,25,0,0,"room-bobo-ready",FULL),TAP(46700,92,50),
    BOBO_VIEW(46740,4,"done",9,8,1,0,"done"),TAP(46800,550,50)
};

static void check_bobo(const struct action_event *event)
{
    static uint8_t atlas[FRAME_BYTES];
    CHECK(asset(-1,event->body,atlas)==0);
    memset(expected,0,sizeof expected);
    int origin=(WIDTH-312)/2+event->minutes;
    int source_x=event->strip%3*208, source_y=event->strip/3*184;
    for (int y=TOOLBAR_BOTTOM;y<404;++y) {
        for (int x=0;x<312;++x) {
            int row=(y-128)*2/3;
            int col=(event->progress?311-x:x)*2/3;
            if (event->wait && row>=132 && row<167 && col>=27 && col<63)
                continue;
            int sample_x=source_x+col;
            if (atlas[(source_y+row)*(WIDTH/8)+sample_x/8] & (128u>>(sample_x%8)))
                expected[y*(WIDTH/8)+(origin+x)/8]|=128u>>((origin+x)%8);
        }
    }
    for (int i=11;i<68;++i) {
        expected[PET_GROUND*(WIDTH/8)+i]=0x30;
        expected[(PET_GROUND+1)*(WIDTH/8)+i]=0x30;
    }
    check_pixels(expected,TOOLBAR_BOTTOM,ROAM_BOTTOM);
}

static void check_market(const struct action_event *event)
{
    CHECK(asset(-1,event->body,expected)==0);
    if (event->strip) change_one_card(expected);
    if (event->wait) {
        static uint8_t offline[FRAME_BYTES];
        CHECK(asset(-1,"boboview-offline",offline)==0);
        copy_tile(expected,offline,MARKET_OFFLINE_X,MARKET_FOOTER_Y,
                  MARKET_OFFLINE_X,MARKET_FOOTER_Y,WIDTH-MARKET_OFFLINE_X,HEIGHT-MARKET_FOOTER_Y);
    }
    CHECK(market_headers==0 && market_footers==event->minutes);
    if (event->progress==6) {
        for (int i=0;i<6;++i) CHECK(market_cards[i]==1);
    } else {
        CHECK(market_cards[0]==event->progress);
        for (int i=1;i<6;++i) CHECK(market_cards[i]==0);
    }
    if (event->walk_x) {
        static uint8_t atlas[MARKET_WALK_BYTES];
        CHECK(asset(-1,"boboview-walk",atlas)==0);
        fill_tile(expected,MARKET_WALK_LEFT,MARKET_FOOTER_Y,MARKET_OFFLINE_X-MARKET_WALK_LEFT,MARKET_WALK_HEIGHT,0);
        const uint8_t *pose=atlas+event->walk_frame*MARKET_WALK_FRAME_BYTES;
        for (int y=0;y<MARKET_WALK_HEIGHT;++y)
            for (int x=0;x<MARKET_WALK_WIDTH;++x) {
                if (pose[y*(MARKET_WALK_WIDTH/8)+x/8] & (128u>>(x%8))) {
                    int dst=event->walk_x+(event->walk_direction>0?MARKET_WALK_WIDTH-1-x:x);
                    expected[(MARKET_FOOTER_Y+y)*(WIDTH/8)+dst/8]|=128u>>(dst%8);
                }
            }
        if (event->walk_refreshes>=0)
            CHECK(market_walk_refreshes==event->walk_refreshes);
        check_pixels(expected,0,HEIGHT);
    } else {
        check_pixels(expected,0,MARKET_FOOTER_Y);
        check_rect_pixels(expected,MARKET_OFFLINE_X,MARKET_FOOTER_Y,WIDTH,HEIGHT);
        check_pixels(expected,MARKET_FOOTER_Y+MARKET_WALK_HEIGHT,HEIGHT);
    }
}
static const struct action_event *events;
static unsigned event_index,event_count,input_index,input_length,rotation;
static struct input_event input[10];
static ssize_t read(int fd,void *ev,size_t size)
{
    if (fd!=1 || input_index>=input_length || size!=sizeof input[0]) return -1;
    memcpy(ev,&input[input_index++],size);
    return size;
}
static int poll(struct pollfd *readers,unsigned count,int timeout)
{
    CHECK(count==3 && event_index<event_count);
    readers[0].revents=readers[1].revents=readers[2].revents=0;
    if (input_index<input_length) {
        readers[0].revents=POLLIN;
        return 1;
    }
    const struct action_event *e=&events[event_index];
    CHECK(e->at>=clock_now);
    if (readers[2].fd==3 && market_ready_at<e->at &&
        (timeout<0 || clock_now+timeout>=market_ready_at)) {
        clock_now=market_ready_at;
        readers[2].revents=POLLIN;
        return 1;
    }
    if (readers[2].fd==4 && bobo_ready_at<e->at &&
        (timeout<0 || clock_now+timeout>=bobo_ready_at)) {
        clock_now=bobo_ready_at;
        readers[2].revents=POLLIN;
        return 1;
    }
    if (timeout>=0 && clock_now+timeout<e->at) {
        clock_now+=timeout;
        return 0;
    }
    clock_now=e->at;
    ++event_index;
    if (e->x<0) {
        int observed=regions;
        int recurring=e->pan==ROOM && ((e->strip==1 && !e->sprite && !strcmp(e->body,"room-bobo-study")) ||
                       ((e->strip==4 || e->strip==8) && e->sprite==10));
        if (recurring && !(e->region_mask&SCENE))
            observed &= ~SCENE;
        if (e->region_mask>=0 && observed!=e->region_mask)
            refresh_failure(observed,e->region_mask,(int)clock_now);
        if (reconnect_test) {
            CHECK(read_pbm("",e->pet?"striped-mouse-working":e->body,expected)==0);
            check_rect_pixels(expected,RECONNECT_LEFT,RECONNECT_TOP,RECONNECT_RIGHT,RECONNECT_BOTTOM);
            struct action_event figure = {
                .body = e->pet ? "bobo-motion-work" : "bobo-motion-search", .strip = e->sprite-1,
            };
            check_bobo(&figure);
        } else if (e->pan==ROOM) {
            check_room(e->body,e->strip,e->minutes,e->progress,e->wait,e->sprite-1,
                       e->round,e->preset,e->choosing);
            if (e->sprite && !recurring && e->region_mask>=0)
                CHECK(e->region_mask&SCENE ? motion_refreshes >= 1 : motion_refreshes == 0);
        } else if (e->pan==MARKET) {
            check_market(e);
        } else if (e->pan==MARKET_DETAIL) {
            if (e->strip) {
                make_detail_bitmap(expected,e->strip);
                if (e->wait) {
                    static uint8_t offline[FRAME_BYTES];
                    CHECK(asset(-1,"boboview-detail-offline",offline)==0);
                    copy_tile(expected,offline,MARKET_OFFLINE_X,MARKET_FOOTER_Y,
                              MARKET_OFFLINE_X,MARKET_FOOTER_Y,WIDTH-MARKET_OFFLINE_X,HEIGHT-MARKET_FOOTER_Y);
                }
            } else {
                CHECK(asset(-1,e->wait?"boboview-detail-offline":"boboview-detail-loading",expected)==0);
            }
            CHECK(detail_updates==e->progress);
            check_pixels(expected,0,HEIGHT);
        } else if (e->sprite==3) {
            check_desk();
            CHECK(note_refreshes==e->minutes);
            if (e->minutes)
                CHECK(!(regions&FULL) && !reply_refreshes);
            make_note_bitmap(e->strip,e->wait,expected);
            check_pixels(expected,ROAM_BOTTOM,HEIGHT);
        } else if (e->sprite==2) {
            check_desk();
            CHECK(reply_refreshes==e->minutes);
            make_reply_bitmap(1,e->strip,expected);
            check_pixels(expected,ROAM_BOTTOM,HEIGHT);
        } else {
            check_desk();
            if (last_scene!=e->scene || last_pet!=e->pet)
                failure((int)(10000000+clock_now*10+last_scene));
            if (e->sprite) {
                check_bobo(e);
            } else if (e->body) {
                CHECK(asset(e->pet,e->body,expected)==0);
                check_pixels(expected,TOOLBAR_BOTTOM,ROAM_BOTTOM);
            }
            if (e->dialog) {
                CHECK(asset(e->pet,e->dialog,expected)==0);
                if (bobo_test && (e->at==26270 || e->at==27750)) {
                    fill_tile(expected,248,484,160,8,0xff);
                    CHECK(usage_refreshes==(e->at==26270) && !dialog_refreshes && !(regions&FULL));
                }
                check_pixels(expected,ROAM_BOTTOM,HEIGHT);
            }
        }
        regions=0;
        motion_refreshes=0;
        reply_refreshes=0;
        note_refreshes=0;
        usage_refreshes=dialog_refreshes=0;
        market_headers=market_footers=market_walk_refreshes=detail_updates=0;
        memset(market_cards,0,sizeof market_cards);
        return 0;
    }
    int raw_x=rotation==0?e->y*2:SCREEN_H-1-e->y*2;
    int raw_y=rotation==0?SCREEN_W-1-e->x*2:e->x*2;
    input[0]=(struct input_event){EV_KEY,BTN_TOUCH,1};
    input[1]=(struct input_event){EV_ABS,ABS_MT_POSITION_X,raw_x};
    input[2]=(struct input_event){EV_ABS,ABS_MT_POSITION_Y,raw_y};
    input[3]=(struct input_event){EV_KEY,BTN_TOUCH,0};
    input[4]=(struct input_event){EV_SYN,SYN_REPORT,0};
    input_length=5;
    if (e->end_x) {
        input[3]=(struct input_event){EV_SYN,SYN_REPORT,0};
        raw_x=rotation==0?e->end_y*2:SCREEN_H-1-e->end_y*2;
        raw_y=rotation==0?SCREEN_W-1-e->end_x*2:e->end_x*2;
        input[4]=(struct input_event){EV_ABS,ABS_MT_POSITION_X,raw_x};
        input[5]=(struct input_event){EV_ABS,ABS_MT_POSITION_Y,raw_y};
        input[6]=(struct input_event){EV_KEY,BTN_TOUCH,0};
        input[7]=(struct input_event){EV_SYN,SYN_REPORT,0};
        input[8]=(struct input_event){EV_KEY,BTN_TOUCH,0};
        input[9]=(struct input_event){EV_SYN,SYN_REPORT,0};
        input_length=10;
    }
    input_index=0;
    readers[0].revents=POLLIN;
    return 1;
}
static void test_time(void)
{
    struct pomodoro timer={0};
    struct toolbar_view view={0};
    CHECK(hit_control(32,26,1,0,view)==SHOW_TIMER);
    CHECK(hit_control(90,76,1,0,view)==SHOW_TIMER);
    CHECK(hit_control(91,50,1,0,view)==NONE);
    CHECK(hit_control(103,50,1,0,view)==NONE);
    CHECK(hit_control(104,26,1,0,view)==SHOW_MARKET);
    CHECK(hit_control(164,76,1,0,view)==SHOW_MARKET);
    CHECK(hit_control(165,50,1,0,view)==NONE);
    CHECK(hit_control(134,77,1,0,view)==NONE);
    CHECK(hit_control(550,50,1,0,view)==EXIT);
    CHECK(toolbar_control(ROOM,&timer,START_FOCUS,1000)==ROOM);
    CHECK(timer_wake(&timer,1001)==61000);
    CHECK(toolbar_view(CLOSED,&timer,60999).minutes==25);
    CHECK(toolbar_view(CLOSED,&timer,61000).minutes==24);
    CHECK(toolbar_control(ROOM,&timer,PAUSE_TIMER,61001)==ROOM);
    CHECK(timer.paused_ms==24*MINUTE-1 && timer_wake(&timer,300000)==-1);
    CHECK(toolbar_control(ROOM,&timer,RESUME_TIMER,300000)==ROOM);
    CHECK(timer_wake(&timer,300000)==359999);
    /* A pause tapped on the last displayed minute cannot start a break. */
    CHECK(toolbar_control(ROOM,&timer,PAUSE_TIMER,timer.deadline)==ROOM);
    CHECK(timer.stage==FOCUS_DONE && !timer.deadline);
    CHECK(toolbar_control(ROOM,&timer,START_BREAK,2200000)==ROOM);
    CHECK(timer.deadline==2500000 && timer.stage==BREAK);
    CHECK(toolbar_control(ROOM,&timer,END_TIMER,2200001)==ROOM);
    CHECK(timer.stage==TIMER_OFF);
}
static void test_motion_rhythm(void)
{
    struct pomodoro timer = {0};
    const int64_t start = 1000;
    struct toolbar_view idle = toolbar_view(ROOM,&timer,start);
    timer_action(&timer,START_FOCUS,start);
    CHECK(timer.deadline==start+25*MINUTE);
    struct toolbar_view focus = toolbar_view(ROOM,&timer,start);
    struct room_motion room = next_room_motion(1,(struct room_motion){0},idle,focus,start);
    int64_t at = start;
    for (int frame=0;frame<12;++frame) {
        CHECK(room.scene==ROOM_BOBO_FOCUS && room.frame==frame);
        room.deadline=at+room_scene_duration(room,focus,at);
        CHECK(next_room_motion(1,room,focus,focus,room.deadline-1).frame==frame);
        if (frame==11)
            break;
        at=room.deadline;
        room=next_room_motion(1,room,focus,focus,at);
    }
    CHECK(at-start>=2700 && at-start<=3100);
    CHECK(room.deadline-at>=5000 && room.deadline-at<=7000);
    room=next_room_motion(1,room,focus,focus,room.deadline);
    CHECK(room.frame==12);
    timer_action(&timer,PAUSE_TIMER,at+100);
    struct toolbar_view paused=toolbar_view(ROOM,&timer,at+100);
    room=next_room_motion(1,room,focus,paused,at+100);
    CHECK(room.frame==11 && room_scene_duration(room,paused,at+100)==0);
    struct toolbar_view outside=paused;
    outside.panel=CLOSED;
    CHECK(next_room_motion(1,room,outside,paused,at+200).frame==11);
    timer_action(&timer,RESUME_TIMER,at+300);
    focus=toolbar_view(ROOM,&timer,at+300);
    CHECK(next_room_motion(1,room,paused,focus,at+300).frame==11);
    for (int64_t sample=0;sample<=10000;sample+=23) {
        CHECK(bobo_quiet_ms(IDLE_POSE,sample)>=4000 && bobo_quiet_ms(IDLE_POSE,sample)<=6000);
        CHECK(bobo_quiet_ms(WORK_POSE,sample)>=5000 && bobo_quiet_ms(WORK_POSE,sample)<=7000);
        CHECK(bobo_quiet_ms(ATTENTION_POSE,sample)>=5000 && bobo_quiet_ms(ATTENTION_POSE,sample)<=8000);
        CHECK(bobo_quiet_ms(DONE_POSE,sample)>=5000 && bobo_quiet_ms(DONE_POSE,sample)<=8000);
        int rest=room_scene_duration(steady_room_motion(1,BREAK),(struct toolbar_view){.stage=BREAK},sample);
        CHECK(rest>=5000 && rest<=8000);
    }
    int idle_ear=0;
    CHECK(bobo_gesture(IDLE_POSE,&idle_ear)==BOBO_ROAM);
    CHECK(bobo_gesture(IDLE_POSE,&idle_ear)==BOBO_EAR);
    CHECK(bobo_gesture(IDLE_POSE,&idle_ear)==BOBO_ROAM);
    enum pose poses[]={WORK_POSE,ATTENTION_POSE,DONE_POSE};
    enum bobo_clip gestures[]={BOBO_KEY,BOBO_GLANCE,BOBO_REST};
    for (int i=0;i<3;++i) {
        struct bobo_motion bobo={0};
        struct movement move={.x=8,.mirror=1};
        CHECK(bobo_gesture(poses[i],&idle_ear)==gestures[i]);
        bobo_start(&bobo,&move,gestures[i],0,start);
        for (int frame=1;frame<=2;++frame) {
            CHECK(bobo_advance(&bobo,&move,poses[i],bobo.deadline));
            CHECK(bobo.index==frame && bobo.clip==gestures[i]);
        }
        CHECK(bobo_advance(&bobo,&move,poses[i],bobo.deadline));
        CHECK(!bobo.deadline && bobo.clip==bobo_pose(poses[i]) && move.x==8 && move.mirror);
    }
}

static void test_preset_timer(void)
{
    struct pomodoro timer = {0};
    int64_t start = 1000;
    struct toolbar_view ready = toolbar_view(ROOM,&timer,start);
    CHECK(room_minutes(ready)==25 && ready.round==0);
    CHECK(hit_control(520,50,0,0,ready)==TOGGLE_PRESETS);
    toolbar_control(ROOM,&timer,TOGGLE_PRESETS,start);
    struct toolbar_view menu = toolbar_view(ROOM,&timer,start);
    CHECK(hit_control(313,345,0,0,menu)==CHOOSE_CLASSIC);
    CHECK(hit_control(225,345,0,0,menu)==DISMISS_PRESETS);
    CHECK(hit_control(250,741,0,0,menu)==DISMISS_PRESETS);
    toolbar_control(ROOM,&timer,CHOOSE_LONG,start);
    toolbar_control(ROOM,&timer,START_FOCUS,start);
    CHECK(timer.deadline==start+50*MINUTE && !timer.choosing);
    CHECK(room_progress(toolbar_view(ROOM,&timer,start+10*MINUTE-1))==0);
    CHECK(room_progress(toolbar_view(ROOM,&timer,start+10*MINUTE))==1);
    CHECK(hit_control(520,50,0,0,toolbar_view(ROOM,&timer,start))==NONE);
    toolbar_control(ROOM,&timer,END_TIMER,start+1);
    CHECK(timer.stage==TIMER_OFF && timer.round==0 && timer.preset==LONG);
    toolbar_control(ROOM,&timer,START_FOCUS,start+2);
    toolbar_control(ROOM,&timer,END_TIMER,timer.deadline);
    CHECK(timer.stage==FOCUS_DONE && timer.round==0);
    toolbar_control(ROOM,&timer,START_BREAK,start+50*MINUTE+10);
    CHECK(timer.deadline==start+60*MINUTE+10);
    toolbar_control(ROOM,&timer,END_TIMER,start+50*MINUTE+20);
    CHECK(timer.round==1 && timer.preset==LONG && timer.stage==TIMER_OFF);
    timer.round=3;
    toolbar_control(ROOM,&timer,START_FOCUS,start);
    toolbar_control(ROOM,&timer,START_BREAK,timer.deadline);
    CHECK(timer.stage==BREAK && timer.deadline==start+65*MINUTE);
    toolbar_control(ROOM,&timer,END_TIMER,start+50*MINUTE+1);
    CHECK(timer.round==0 && timer.preset==LONG && timer.stage==TIMER_OFF);
}

static void test_reconnect_touch(void)
{
    struct toolbar_view desk = {0};
    CHECK(hit_control(208,52,0,0,desk)==NONE);
    CHECK(hit_control(147,715,0,0,desk)==NONE);
    desk.notice=RECONNECT_SEARCHING;
    CHECK(hit_control(147,715,0,0,desk)==NONE);
    desk.notice=RECONNECT_OFFLINE;
    CHECK(hit_control(147,715,0,0,desk)==NETWORK_RETRY);
    CHECK(hit_control(242,715,0,0,desk)==NONE);
    desk.panel=ROOM;
    CHECK(hit_control(147,715,0,0,desk)!=NETWORK_RETRY);
}

EXPORT(test) int test(int demo,int rotate,int english)
{
    english_assets=english;
    test_time();
    test_motion_rhythm();
    test_preset_timer();
    test_reconnect_touch();
    clock_now=demo==5?1200:1000;
    rotation=rotate;
    regions=motion_refreshes=0;
    reaches=presses=0;
    market_headers=market_footers=market_walk_refreshes=market_calls=0;
    reconnect_test=demo==11;
    reconnect_retries=0;
    market_test=demo==3;
    detail_test=demo==10;
    detail_calls=detail_updates=0;
    bobo_test=demo==5;
    reply_test=demo==7;
    note_test=demo==8;
    reply_refreshes=note_refreshes=0;
    usage_refreshes=dialog_refreshes=0;
    input_index=input_length=0;
    bobo_revision=0;
    memset(market_cards,0,sizeof market_cards);
    event_index=0;
    events=reconnect_test?reconnect_events:detail_test?detail_events:demo==9?rhythm_events:note_test?note_events:reply_test?reply_events:demo==6?default_pet_events:bobo_test?bobo_events:demo==4?market_demo_events:demo==3?market_events:
           demo==2?work_events:demo?demo_events:live;
    event_count=reconnect_test?sizeof reconnect_events/sizeof *reconnect_events:
                detail_test?sizeof detail_events/sizeof *detail_events:
                demo==9?sizeof rhythm_events/sizeof *rhythm_events:
                note_test?sizeof note_events/sizeof *note_events:
                reply_test?sizeof reply_events/sizeof *reply_events:
                demo==6?sizeof default_pet_events/sizeof *default_pet_events:
                bobo_test?sizeof bobo_events/sizeof *bobo_events:
                demo==4?sizeof market_demo_events/sizeof *market_demo_events:
                demo==3?sizeof market_events/sizeof *market_events:
                demo==2?sizeof work_events/sizeof *work_events:
                demo?sizeof demo_events/sizeof *demo_events:sizeof live/sizeof *live;
    struct screen fake={{sizeof pixels[0]},{rotate},(uint8_t *)pixels};
    CHECK(asset(-1,"toolbar",atlas_copy)==0);
    CHECK(asset(-1,"room-ui",room_tiles)==0);
    int offline_demo=demo!=0 && demo!=3 && !detail_test && !bobo_test && !reply_test && !note_test && !reconnect_test;
    int pet=demo==2?0:DEFAULT_PET;
    CHECK(local_frame("",pet,offline_demo?"working":bobo_test?"idle":"offline",base_bits)==0);
    CHECK(display_loop(&fake,1,-1,"",offline_demo,pet,base_bits)==0);
    if (demo==3) CHECK(market_calls==6);
    if (demo==4) CHECK(market_calls==0);
    if (detail_test) CHECK(detail_calls==8);
    if (reconnect_test) CHECK(reconnect_retries==1);
    CHECK(event_index==event_count);
    if (demo==2) CHECK(reaches==1 && presses==2);
    return 0;
}
