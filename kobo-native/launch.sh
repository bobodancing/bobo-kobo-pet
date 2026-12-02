#!/bin/sh
umask 077
PATH=/bin:/usr/bin:/sbin:/usr/sbin
export PATH
app="$(dirname "$0")"
runtime=/tmp/kobo-desk-pet
log="$app/startup.log"

stage() { printf '%s\n' "$*" >&3; }
fail() { stage "$*"; exit 1; }

# NickelMenu hides command output in normal use. Save the last attempt on USB.
exec 3>"$log"
exec 2>&3
stage "Kobo Desk Pet v0.2.2 startup"
uname -m >&3
test -r "$app/web/index.html.kdp" || fail "Missing application page."
test -r "$app/kobo-desk-pet" || fail "Missing application binary."

# The service does not keep its executable or working directory on the USB volume.
mkdir -p "$runtime" || fail "Cannot create the runtime directory."
cd "$runtime" || fail "Cannot enter the runtime directory."
staging="$runtime/staging.$$"
mkdir "$staging" || fail "Cannot create the staging directory."
trap 'rm -f "$staging/kobo-desk-pet"; rmdir "$staging"' 0
cp "$app/kobo-desk-pet" "$staging/kobo-desk-pet" || fail "Cannot stage the ARM program."
chmod 700 "$staging/kobo-desk-pet" || fail "Cannot mark the ARM program executable."
mv -f "$staging/kobo-desk-pet" ./kobo-desk-pet || fail "Cannot prepare the ARM program."
stage "Starting the local ARM program."
start_local() { KOBO_DESK_PET_APP="$app" ./kobo-desk-pet --start 3>&-; }
start_local
result=$?
# The ARM program exits 10 only when the loopback IPv4 address is unavailable.
if test "$result" -eq 10; then
    stage "Local address unavailable. Enabling Kobo loopback 127.0.0.1."
    if command -v ifconfig >/dev/null 2>&1; then
        ifconfig lo 127.0.0.1 netmask 255.0.0.0 up || fail "Cannot configure Kobo loopback."
    elif test -x /bin/busybox; then
        /bin/busybox ifconfig lo 127.0.0.1 netmask 255.0.0.0 up || fail "Cannot configure Kobo loopback."
    else
        fail "No ifconfig command available to configure Kobo loopback."
    fi
    stage "Retrying the local ARM program."
    start_local
    result=$?
fi
test "$result" -eq 0 || fail "ARM program exited with status $result."
stage "Local program started or was already running."
