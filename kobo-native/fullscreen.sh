#!/bin/sh
umask 077
PATH=/bin:/usr/bin:/sbin:/usr/sbin
export PATH

app="$(dirname "$0")"
runtime=/tmp/kobo-desk-pet
log="$app/fullscreen.log"
report() { printf '%s\n' "$*" >>"$log"; }
case "${1:-}" in
    demo) mode=--fullscreen-demo ;;
    auto)
        if test -s "$app/host.conf"; then
            mode=--fullscreen
        else
            mode=--fullscreen-demo
        fi
        ;;
    "") mode=--fullscreen ;;
    *) exit 2 ;;
esac

printf '%s\n' "Starting Kobo Desk Pet $mode." >"$log"
mkdir -p "$runtime" || { report "Cannot create runtime directory."; exit 1; }
staging="$runtime/fullscreen.$$"
mkdir "$staging" ||
    { report "Cannot stage fullscreen program."; exit 1; }
trap 'rm -f "$staging/kobo-desk-pet" "$staging/log"; rmdir "$staging"' 0

find_pid() {
    if command -v pidof >/dev/null 2>&1; then
        pidof "$1"
    else
        /bin/busybox pidof "$1"
    fi
}

log_home_tab() {
    # Keep only the tab and direct-launch messages. Other logs may contain URLs.
    logread 2>/dev/null |
        grep -E "cfg\(NM_CONFIG_TYPE_EXPERIMENTAL\) : menu_main_15505_(label|icon|icon_active):|nm_menu_pixmap:|Adding main menu button in tab bar|direct tab action '桌上寵物'" |
        tail -n 12
}

run() {
    cp "$app/kobo-desk-pet" "$staging/kobo-desk-pet" &&
        chmod 700 "$staging/kobo-desk-pet" || return 1
    # Allow NickelMenu to close before taking the framebuffer snapshot.
    sleep 1
    nickel="$(find_pid nickel)"
    watchdog="$(find_pid sickel)"
    case "$nickel" in ""|*[!0-9]*) echo "Cannot identify Nickel."; return 1 ;; esac
    case "$watchdog" in ""|*[!0-9]*) echo "Cannot identify the Kobo watchdog."; return 1 ;; esac
    log_home_tab
    KOBO_DESK_PET_APP="$app" "$staging/kobo-desk-pet" "$mode" "$nickel" "$watchdog"
}

run >"$staging/log" 2>&1
result=$?
if test "$result" -eq 0; then
    echo "Fullscreen closed." >>"$staging/log"
fi
cat "$staging/log" >>"$log"
exit "$result"
