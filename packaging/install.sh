#!/bin/sh
# OsintPeek: one file that installs the program and everything it needs, on any common Linux.
#
#   double-click                          installs, or updates, in a window
#   sh osintpeek-linux.run                the same in a terminal
#   sh osintpeek-linux.run --uninstall    removes the program; your searches stay
#
# It runs as you. Only the packages of your distribution are installed as administrator:
# the system asks for the password itself, this file never sees it.
# build_installer.py puts the program (a Python wheel) after the last line.
set -u
umask 022
{ # the shell reads all of it before it starts, so the file may be replaced meanwhile

VERSION='@VERSION@' WHEEL='@WHEEL@' WHEEL_SHA='@SHA@'
PYTHON_TAG=20261215 PYTHON_VERSION=3.13.18
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
APP=$DATA/osintpeek-app VENV=$DATA/osintpeek-app/venv LINK=$HOME/.local/bin/osintpeek WORK=$HOME/osintpeek
# Until version 0.15 the program was called usertrace. That one is replaced; its searches and settings
# stay where they are and are used further.
OLD=$DATA/usertrace-app OLD_LINK=$HOME/.local/bin/usertrace OLD_PROFILE=/etc/apparmor.d/usertrace
[ -d "$HOME/usertrace/results" ] && [ ! -d "$WORK/results" ] && WORK=$HOME/usertrace
PROFILE=/etc/apparmor.d/osintpeek
LOG=${XDG_CACHE_HOME:-$HOME/.cache}/osintpeek-install.log
ACTION=install SYSTEM=yes BROWSER=yes OPENED='' WINDOW='' PACKAGED='' LATIN='' TEMPORARY='' SURE='' TONGUE=${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}

while [ $# -gt 0 ]; do
    case $1 in
        --uninstall) ACTION=uninstall ;;
        --no-system) SYSTEM=no ;;      # no administrator, only what is possible without
        --no-browser) BROWSER=no ;;    # without Chromium for blocked sites and screenshots
        --sure) SURE=yes ;;            # the program has asked already
        --lang) shift; TONGUE=${1:-} ;;
        --gui) WINDOW=yes ;;           # even when it was started from a terminal
        --packaged) PACKAGED=yes SYSTEM=no ;; # the first start of the .deb or .rpm package
        --opened) OPENED=yes ;;        # in a terminal window that this file opened
        --temporary) TEMPORARY=yes ;;  # a copy that the installer of the .tar.gz has unpacked
        --latin) LATIN=yes ;;          # that window cannot write Arabic
        -h|--help) sed -n '2,9s/^# \{0,1\}//p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

ARABIC=''
case $TONGUE in
    ar*) ARABIC=yes SPEAK=ar ;;
    zh[_-]TW*|zh[_-]HK*|zh[_-]MO*|zh[_-]Hant*) SPEAK=zh-Hant ;;
    zh*) SPEAK=zh-Hans ;;
    es*|fr*|de*|pt*|ru*|ja*|ko*) SPEAK=$(printf %.2s "$TONGUE") ;;
    *) SPEAK=en ;;
esac
# The installer speaks the language of the system; the program itself always starts in English.
[ "$LATIN" ] && [ $SPEAK = ar ] && ARABIC='' SPEAK=en
have() { command -v "$1" >/dev/null 2>&1; }
DISPLAYED=${DISPLAY:-}${WAYLAND_DISPLAY:-}
[ ! -t 0 ] && [ -z "$OPENED" ] && WINDOW=yes
DIALOGS=''
if [ "$WINDOW" ] && [ "$DISPLAYED" ]; then
    if have zenity; then DIALOGS=zenity; elif have kdialog && have dbus-send; then DIALOGS=kdialog; fi
    # Without a tool for dialogs one is installed first, once the system has asked for the password.
    if [ -z "$DIALOGS" ] && [ $ACTION = install ] && [ $SYSTEM = yes ] && ! [ -e /run/ostree-booted ]; then
        DIALOG_TOOL=zenity
        case ${XDG_CURRENT_DESKTOP:-} in *KDE*) DIALOG_TOOL=kdialog ;; esac
        while read -r manager command; do
            have $manager && { DIALOGS=later DIALOG_FIRST="$command $DIALOG_TOOL"; break; }
        done <<MANAGERS
apt-get apt-get -o DPkg::Lock::Timeout=300 update -q; DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y -q --no-install-recommends
dnf dnf -y -q install
pacman pacman -S --needed --noconfirm
zypper zypper -q --non-interactive install
apk apk add -q
xbps-install xbps-install -Sy
MANAGERS
    fi
fi
PART=2 # percent
words() { if [ "$ARABIC" ]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi; }
bar() { # text: in the progress window
    case $BAR in
        zenity) printf '%s\n# %s\n' "$PART" "$1" >&3 ;;
        '') ;;
        *) set -- "$1" $BAR
            dbus-send --type=method_call --dest="$2" "$3" org.kde.kdialog.ProgressDialog.setLabelText "string:$1"
            dbus-send --type=method_call --dest="$2" "$3" org.freedesktop.DBus.Properties.Set string:org.kde.kdialog.ProgressDialog \
                string:value "variant:int32:$PART" ;;
    esac
}
BAR=''
open_bar() {
    case $DIALOGS in
        zenity) mkfifo "$TEMP/bar"
            zenity --progress --title=OsintPeek --width=480 --auto-close --auto-kill --text=OsintPeek <"$TEMP/bar" &
            exec 3>"$TEMP/bar"; BAR=zenity ;;
        kdialog) BAR=$(kdialog --title OsintPeek --progressbar OsintPeek 100) ;;
    esac
}
close_bar() {
    case $BAR in
        zenity) echo 100 >&3; exec 3>&- ;;
        '') ;;
        *) set -- $BAR; dbus-send --type=method_call --dest="$1" "$2" org.kde.kdialog.ProgressDialog.close ;;
    esac
    BAR=''
}
ask() { # yes or no
    case $DIALOGS in
        zenity) zenity --question --title=OsintPeek --width=420 --text="$(words "$@")" ;;
        kdialog) kdialog --title OsintPeek --yesno "$(words "$@")" ;;
        later) in_terminal; return 1 ;;
        *) printf '%s [y/N] ' "$(words "$@")"; read -r answer; case $answer in [yY]*|ن*) ;; *) return 1 ;; esac ;;
    esac
}
tell() { # info or error, then the two texts
    kind=$1; shift
    case $DIALOGS in
        zenity) zenity "--$kind" --title=OsintPeek --width=420 --text="$(words "$@")" ;;
        kdialog) [ $kind = info ] && kind=msgbox; kdialog --title OsintPeek "--$kind" "$(words "$@")" ;;
        later) have notify-send && notify-send OsintPeek "$(words "$@")" ;;
    esac
}
# Arabic in a dialog needs a locale with UTF-8, also where the chosen one was never generated.
[ "$(locale charmap 2>&1)" = UTF-8 ] || export LC_ALL=C.UTF-8
say() { words "$@"; bar "$(words "$@")"; }
step() { printf '\n\033[1m'; say "$@"; printf '\033[0m'; }
finish() {
    [ -n "${TEMP:-}" ] && rm -rf "$TEMP"
    [ "$TEMPORARY" ] && rm -f "$0"
    if [ "$OPENED" ]; then say 'Press Enter to close.' 'اضغط Enter للإغلاق.'; read -r _; fi
}
die() { printf '\n\033[31m'; words "$@"; printf '\033[0m'; close_bar; tell error "$@"; exit 1; }

if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
    die 'Run this without sudo. It asks for the password when it needs it.' \
        'شغّل الملف دون sudo، وسيطلب كلمة المرور عندما يحتاجها.'
fi

# Without a terminal the desktop asks for the password (pkexec) and shows what happens.
# Where it has no dialogs for that, a terminal window is opened instead.
if [ "$DIALOGS" ] && ! have pkexec && [ $SYSTEM = yes ]; then DIALOGS=''; fi
in_terminal() { # starts again in a terminal window; comes back only where there is none
    [ "$DISPLAYED" ] && [ -z "$OPENED" ] || return 1
    SELF=$(readlink -f "$0")
    set -- sh "$SELF" --opened --lang "$TONGUE"
    [ $ACTION = uninstall ] && set -- "$@" --uninstall
    [ $SYSTEM = no ] && set -- "$@" --no-system
    [ $BROWSER = no ] && set -- "$@" --no-browser
    [ "$TEMPORARY" ] && set -- "$@" --temporary
    for t in konsole ptyxis gnome-terminal kgx xfce4-terminal mate-terminal tilix qterminal lxterminal \
             kitty alacritty foot wezterm ghostty terminology x-terminal-emulator xterm; do
        have $t || continue
        close_bar
        [ -n "${TEMP:-}" ] && rm -rf "$TEMP"
        case $t in
            gnome-terminal|ptyxis|kgx|mate-terminal) exec $t -- "$@" ;;
            xfce4-terminal|tilix) exec $t -x "$@" ;;
            konsole|qterminal|lxterminal) exec $t -e "$@" ;;
            kitty|foot) exec $t "$@" --latin ;;
            wezterm) exec $t start -- "$@" --latin ;;
            *) exec $t -e "$@" --latin ;;
        esac
    done
    return 1
}
if [ "$WINDOW" ] && [ -z "$DIALOGS" ]; then in_terminal; fi
trap finish EXIT
trap 'exit 130' INT TERM HUP
trap '' PIPE
TEMP=$(mktemp -d) || exit 1
if [ "$DIALOGS" ]; then mkdir -p "${LOG%/*}" && exec >"$LOG" 2>&1; fi

# -- the administrator --------------------------------------------------------------------------
ROOT=''
if [ "$(id -u)" = 0 ]; then ROOT=none; elif have sudo; then ROOT=sudo; elif have doas; then ROOT=doas
elif have su; then ROOT=su; fi
[ "$DIALOGS" ] && [ "$ROOT" != none ] && ROOT=pkexec
as_root() { # one command line for sh; in English, because some of the answers are read
    set -- "export LC_ALL=C.UTF-8
$1"
    case $ROOT in
        none) sh -c "$1" ;;
        sudo) sudo sh -c "$1" ;;
        doas) doas sh -c "$1" ;;
        pkexec) # its window shows the command: a name there says more than a long script
            printf ": > '%s'\n%s\n" "$TEMP/allowed" "$1" > "$TEMP/osintpeek-setup"; rm -f "$TEMP/allowed"
            pkexec --disable-internal-agent sh "$TEMP/osintpeek-setup" 2>"$TEMP/errors"; result=$?
            cat "$TEMP/errors" >&2
            [ -e "$TEMP/allowed" ] && return $result
            grep -q 'No authentication agent' "$TEMP/errors" && return 125
            return 124 ;;
        su) say 'Password of the administrator (root):' 'كلمة مرور المدير (root):'; su root -c "$1" ;;
        *) return 1 ;;
    esac
}

admin() { # as_root, and what to do when there was no password
    while :; do
        if [ "$DIALOGS" ] && [ -z "$BAR" ] && [ "$ROOT" = pkexec ] && [ $ACTION = install ]; then
            # The progress window comes after the password: its Cancel button could take the Enter key.
            if [ "$DIALOGS" = later ]; then
                READY=$TEMP/dialogs
                as_root "$DIALOG_FIRST
: > '$READY'
$1" &
            else
                READY=$TEMP/allowed DIALOG_TOOL=$DIALOGS
                as_root "$1" &
            fi
            task=$!
            while kill -0 $task 2>/dev/null; do
                sleep 1
                if [ -z "$BAR" ] && [ -e "$READY" ] && have $DIALOG_TOOL; then
                    DIALOGS=$DIALOG_TOOL; open_bar; bar "$(words '1/4 Installing system packages...' '1/4 تثبيت حزم النظام...')"
                fi
            done
            wait $task
        else as_root "$1"; fi
        result=$?
        [ "$ROOT" = pkexec ] || return $result
        case $result in
            125) # a small desktop without a window for passwords
                in_terminal; return 1 ;;
            124) [ "$DIALOGS" = later ] && exit 130 # nothing has been changed yet
                ask 'The password is needed for the packages of the system. Try again?' \
                    'كلمة المرور لازمة لحزم النظام. هل تريد المحاولة مرة أخرى؟' || return 1 ;;
            *) return $result ;;
        esac
    done
}

own() { [ -f "$APP/.osintpeek-app" ]; } # only a folder that this file made is ever removed

if [ $ACTION = uninstall ]; then
    [ -d "$APP" ] || die 'osintpeek is not installed.' 'البرنامج غير مثبت.'
    [ "$DIALOGS" ] && [ -z "$SURE" ] && { ask 'Remove OsintPeek from this computer? Your saved searches stay.' \
        'هل تريد إزالة OsintPeek من هذا الجهاز؟ تبقى أبحاثك المحفوظة.' || exit 0; }
    own || die "$APP was not made by this installer." "المجلد $APP لم ينشئه هذا المثبت."
    case $(readlink "$LINK" 2>/dev/null) in "$VENV"/*) rm -f "$LINK" ;; esac
    if grep -qs "$APP/" "$DATA/applications/osintpeek.desktop"; then
        rm -f "$DATA/applications/osintpeek.desktop" "$DATA/icons/hicolor/scalable/apps/osintpeek.svg"
    fi
    if grep -qs "$VENV" $PROFILE; then
        admin "apparmor_parser -R $PROFILE; rm -f $PROFILE" ||
            say "Could not remove $PROFILE" "تعذر حذف $PROFILE"
    fi
    if have dpkg && dpkg -s osintpeek >/dev/null 2>&1; then admin 'apt-get remove -y -q osintpeek'
    elif have rpm && rpm -q osintpeek >/dev/null 2>&1; then
        admin 'if command -v dnf >/dev/null; then dnf -y -q remove osintpeek; else zypper -q --non-interactive remove osintpeek; fi'
    fi
    rm -rf "$APP"
    [ -L "$OLD" ] && rm -f "$OLD"
    case $(readlink "$OLD_LINK" 2>/dev/null) in "$VENV"/*) rm -f "$OLD_LINK" ;; esac
    step 'OsintPeek has been removed.' 'أزيل البرنامج.'
    tell info "OsintPeek has been removed. Your searches stay in $WORK" "أزيل البرنامج. أبحاثك باقية في $WORK"
    say "Your searches in $WORK, your settings, and the packages of the distribution stay." \
        "بقيت أبحاثك في $WORK وإعداداتك وحزم التوزيعة كما هي."
    exit 0
fi

# -- what kind of system ------------------------------------------------------------------------
[ "$(uname -s)" = Linux ] || die 'This file is for Linux.' 'هذا الملف خاص بلينكس.'
about() { (. /etc/os-release && eval "printf '%s' \"\${$1:-}\"") 2>/dev/null; } # its names stay out of this file
ID=$(about ID) NAME=$(about PRETTY_NAME)
[ "$ID" = nixos ] && die 'NixOS does not run programs that were built for other systems.' \
    'نظام NixOS لا يشغّل البرامج المبنية للأنظمة الأخرى.'
MACHINE=$(uname -m)
case $MACHINE in x86_64|aarch64) ;; *) MACHINE=other ;; esac
LIBC=gnu; ls /lib/ld-musl-* >/dev/null 2>&1 && LIBC=musl

MANAGER=''
for m in apt-get dnf pacman zypper apk xbps-install yum; do have $m && { MANAGER=$m; break; }; done
# Systems whose own files are read-only bring the libraries of a desktop with them.
if [ -e /run/ostree-booted ] || [ "$ID" = steamos ] || have transactional-update; then MANAGER=''; fi
[ $SYSTEM = no ] && MANAGER=''

# Ubuntu forbids the sandbox of web pages to programs that have no AppArmor profile.
RESTRICTED=''
[ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null)" = 1 ] && RESTRICTED=yes

[ "$DIALOGS" ] && { [ -z "$MANAGER" ] || [ "$ROOT" = none ]; } && open_bar
step "OsintPeek $VERSION - ${NAME:-Linux}" "OsintPeek $VERSION - ${NAME:-Linux}"
FREE=$(df -Pk "$HOME" | { read -r _; read -r _ _ _ free _; echo $((${free:-9999999} / 1024)); })
if [ ! -d "$VENV" ] && [ "${FREE:-9999}" -lt 2500 ]; then
    die "2.5 GB of free space are needed in $HOME, and $FREE MB are left." \
        "يلزم 2.5 غ.ب من المساحة الفارغة في $HOME، والمتبقي $FREE م.ب."
fi

tail -n +@LINE@ "$0" > "$TEMP/$WHEEL"
[ "$(sha256sum "$TEMP/$WHEEL" | cut -d' ' -f1)" = "$WHEEL_SHA" ] ||
    die 'This file is damaged. Download it again.' 'هذا الملف تالف. نزّله من جديد.'

# -- packages of the distribution ---------------------------------------------------------------
if [ "$RESTRICTED" ] && [ "$MANAGER" ] && ! grep -qs "$VENV/" $PROFILE; then
    cat > "$TEMP/profile" <<PROFILE_END
# Lets the window of OsintPeek put web pages into a sandbox. Made by its installer.
abi <abi/4.0>,
include <tunables/global>
profile osintpeek "$VENV/{bin/python*,lib/python*/site-packages/PySide6/Qt/libexec/QtWebEngineProcess}" flags=(unconfined) {
  userns,
  include if exists <local/osintpeek>
}
PROFILE_END
fi
packages() { # everything that needs the administrator in one go: the password is asked once
    admin "( $1
) ; result=\$?
if [ -f '$TEMP/profile' ]; then install -m 644 '$TEMP/profile' $PROFILE && apparmor_parser -r $PROFILE; fi
if grep -qs '$OLD/' $OLD_PROFILE; then apparmor_parser -R $OLD_PROFILE; rm -f $OLD_PROFILE; fi
exit \$result"
}
if [ "$MANAGER" ]; then
    if [ $ROOT != none ]; then
        say 'Packages of your distribution are installed first. Your password is asked by the system, not by OsintPeek.' \
            'تُثبَّت أولًا حزم من توزيعتك. النظام نفسه يطلب كلمة المرور، ولا يراها البرنامج.'
    fi
    step '1/4 Installing system packages...' '1/4 تثبيت حزم النظام...'
fi

# rpm packages can be asked for by the library that they contain, whatever they are called.
SONAMES='libnss3.so libnssutil3.so libsmime3.so libnspr4.so libasound.so.2 libxcb-cursor.so.0 libxkbcommon.so.0
libxkbcommon-x11.so.0 libEGL.so.1 libGL.so.1 libOpenGL.so.0 libGLX.so.0 libdbus-1.so.3 libfontconfig.so.1
libfreetype.so.6 libX11.so.6 libX11-xcb.so.1 libXcomposite.so.1 libXdamage.so.1 libXrandr.so.2 libXtst.so.6
libXext.so.6 libXi.so.6 libxcb-randr.so.0 libXfixes.so.3 libatomic.so.1 libwayland-server.so.0 libxcb-icccm.so.4 libxcb-image.so.0 libxcb-keysyms.so.1 libxcb-render-util.so.0
libxcb-shape.so.0 libxcb-xinerama.so.0 libxcb-xkb.so.1 libxkbfile.so.1 libgbm.so.1 libdrm.so.2 libatk-1.0.so.0
libatk-bridge-2.0.so.0 libatspi.so.0 libcups.so.2 libpango-1.0.so.0 libcairo.so.2 libwayland-client.so.0
libwayland-cursor.so.0 libwayland-egl.so.1 libgssapi_krb5.so.2 libgthread-2.0.so.0 libudev.so.1 libz.so.1'
capabilities() { for s in $1; do printf " '%s()(64bit)'" "$s"; done; }

system_packages() {
    case $MANAGER in
        apt-get)
            packages "$(cat <<'APT'
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
apt="apt-get -o DPkg::Lock::Timeout=300"
$apt update -q || echo "apt-get update: not everything could be read"
# Names differ between releases (libasound2, libasound2t64): only those that exist here.
there() { for p; do apt-cache policy "$p" 2>/dev/null | grep -q 'Candidate: [^(]' && printf ' %s' "$p"; done; }
want=$(there python3 python3-venv ca-certificates curl tar xdg-utils libnotify-bin fonts-noto-core libnss3 libnspr4 \
  libasound2t64 libxcb-cursor0 libxkbcommon0 libxkbcommon-x11-0 libegl1 libgl1 libopengl0 libglx0 libdbus-1-3 \
  libfontconfig1 libfreetype6 libx11-6 libx11-xcb1 libxcomposite1 libxdamage1 libxrandr2 libxtst6 libxext6 libxfixes3 \
  libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 \
  libxkbfile1 libgbm1 libdrm2 libwayland-client0 libwayland-cursor0 libwayland-egl1 libpango-1.0-0 libcairo2 \
  libgssapi-krb5-2 libudev1 libatomic1 libwayland-server0 libxi6 libxcb-randr0)
for pair in libasound2t64:libasound2 libatk1.0-0t64:libatk1.0-0 libatk-bridge2.0-0t64:libatk-bridge2.0-0 \
            libatspi2.0-0t64:libatspi2.0-0 libcups2t64:libcups2 libglib2.0-0t64:libglib2.0-0; do
  one=$(there "${pair%%:*}"); [ "$one" ] || one=$(there "${pair#*:}"); want="$want $one"
done
[ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null)" = 1 ] ||
  want="$want $(there python3-pyside6.qtwebenginewidgets python3-pyside6.qtwebenginecore python3-pyside6.qtwidgets)"
$apt install -y -q --no-install-recommends $want && exit
# One package that cannot be fetched must not keep the others away.
for one in $want; do $apt install -y -qq --no-install-recommends "$one" >/dev/null 2>&1 || { echo "missing: $one"; failed=yes; }; done
[ -z "${failed:-}" ]
APT
)" ;;
        dnf|yum)
            packages "$MANAGER -y -q install python3 ca-certificates curl tar xdg-utils libnotify
$MANAGER -y -q install python3-pyside6 2>/dev/null
$MANAGER -y -q install google-noto-sans-arabic-fonts 2>/dev/null
$MANAGER -y -q install$(capabilities "$SONAMES") ||
  for one in$(capabilities "$SONAMES"); do $MANAGER -y -q install \"\$one\" 2>/dev/null; done; true" ;;
        zypper)
            packages "z='zypper -q --non-interactive'; \$z install python3 ca-certificates-mozilla curl tar gzip xdg-utils libnotify-tools
for p in python3-pyside6 noto-sans-arabic-fonts; do \$z install \$p 2>/dev/null; done
\$z install$(capabilities "$SONAMES") ||
  for one in$(capabilities "$SONAMES"); do \$z install \"\$one\" 2>/dev/null; done; true" ;;
        pacman)
            # Never `-Sy` alone: Arch breaks when only some packages are new.
            packages "pacman -S --needed --noconfirm python pyside6 qt6-webengine at-spi2-core xdg-utils libnotify noto-fonts curl tar" && return 0
            ask 'The package lists are too old. Arch can only install together with a full update of the system. Update the system now?' \
                'قوائم الحزم قديمة. نظام Arch لا يثبّت إلا مع تحديث كامل للنظام. هل تريد تحديث النظام الآن؟' || return 1
            packages "pacman -Syu --needed --noconfirm python pyside6 qt6-webengine at-spi2-core xdg-utils libnotify noto-fonts curl tar" ;;
        apk)
            packages "apk add -q python3 py3-pip py3-pyside6 qt6-qtwebengine qt6-qtwayland xdg-utils libnotify font-noto font-noto-arabic curl tar ca-certificates" ;;
        xbps-install)
            packages "xbps-install -Syu xbps && xbps-install -y python3 python3-pyside6-webengine python3-pyside6-widgets python3-pyside6-printsupport python3-pyside6-webchannel python3-pyside6-network qt6-wayland mesa-dri libatomic at-spi2-core nss alsa-lib xdg-utils libnotify noto-fonts-ttf curl tar ca-certificates" ;;
    esac
}
if [ "$MANAGER" ]; then
    system_packages || say 'Not every system package could be installed. Going on with what is there.' \
                           'تعذر تثبيت بعض حزم النظام. نكمل بما هو موجود.'
    [ "$DIALOGS" = later ] && DIALOGS=''
    [ "$DIALOGS" ] && [ -z "$BAR" ] && open_bar
elif [ -z "$PACKAGED" ]; then
    say 'System packages are left as they are.' 'تُترك حزم النظام كما هي.'
fi

# -- Python -------------------------------------------------------------------------------------
PART=35
step '2/4 Preparing Python...' '2/4 تجهيز بايثون...'
if [ -d "$APP" ] && ! own; then die "$APP exists and is not from this installer." "المجلد $APP موجود وليس من هذا المثبت."; fi
mkdir -p "$APP" "$WORK" "$HOME/.local/bin" || die "Cannot write to $DATA" "تعذرت الكتابة في $DATA"
: > "$APP/.osintpeek-app"

fetch() { # address, file
    if have curl; then curl -fL --retry 3 --connect-timeout 20 -sS -o "$2" "$1"; else wget -q -O "$2" "$1"; fi
}
usable() { "$1" -c 'import sys, venv, ensurepip; sys.exit(not (3, 10) <= sys.version_info[:2] <= (3, 15))' 2>/dev/null; }
own_python() { # for distributions whose Python is too old
    case $MACHINE-$LIBC in
        x86_64-gnu) sum=ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7 ;;
        aarch64-gnu) sum=6ba18019c976442543df14609e3c8d32943a85dff417900cea3fc9290a61748d ;;
        x86_64-musl) sum=f093e613b828749f8c2bfc7eee4196a0bb1f45604f505d98a48ebe1d4d536f1d ;;
        aarch64-musl) sum=4e693dc43ad086c61369faea8cb04d71fd146bf0b1b886a65f74ad26910046a8 ;;
        *) return 1 ;;
    esac
    PYTHON=$APP/python-$PYTHON_VERSION/bin/python3
    usable "$PYTHON" && return 0
    say 'The Python of this system is too old. Downloading a newer one for OsintPeek only (30 MB).' \
        'بايثون النظام قديم. يُنزَّل إصدار أحدث للبرنامج وحده (30 م.ب).'
    fetch "https://github.com/astral-sh/python-build-standalone/releases/download/$PYTHON_TAG/cpython-$PYTHON_VERSION%2B$PYTHON_TAG-$MACHINE-unknown-linux-$LIBC-install_only_stripped.tar.gz" "$TEMP/python.tar.gz" || return 1
    [ "$(sha256sum "$TEMP/python.tar.gz" | cut -d' ' -f1)" = $sum ] || return 1
    tar -xzf "$TEMP/python.tar.gz" -C "$TEMP" && rm -rf "$APP/python-$PYTHON_VERSION" &&
        mv "$TEMP/python" "$APP/python-$PYTHON_VERSION" && usable "$PYTHON"
}
PYTHON=''
for p in python3 python3.14 python3.13 python3.12 python3.11 python3.10; do
    if have $p && usable $p; then PYTHON=$(command -v $p); break; fi
done
[ "$PYTHON" ] || own_python || die 'No usable Python could be found or downloaded.' 'لم يوجد بايثون مناسب ولم يمكن تنزيله.'
"$PYTHON" --version

# -- the program --------------------------------------------------------------------------------
PART=45
step '3/4 Installing OsintPeek and its libraries...' '3/4 تثبيت البرنامج ومكتباته...'
# An environment that belongs to another Python is made again.
WANTED=$("$PYTHON" -c 'import sys; print(sys.base_prefix, *sys.version_info[:2])')
[ "$(cat "$APP/python" 2>/dev/null)" = "$WANTED" ] && "$VENV/bin/python3" -c '' 2>/dev/null || {
    rm -rf "$VENV"
    # Copies: an AppArmor profile then concerns osintpeek only, not every Python program.
    "$PYTHON" -m venv ${RESTRICTED:+--copies} "$VENV" || die 'Could not make the environment.' 'تعذر إنشاء بيئة البرنامج.'
    printf '%s\n' "$WANTED" > "$APP/python"
}
pip() { "$VENV/bin/python3" -m pip --disable-pip-version-check install -q --retries 5 --timeout 40 "$@"; }
pip --upgrade pip
pip --upgrade --force-reinstall --no-deps "$TEMP/$WHEEL" || die 'The program could not be installed.' 'تعذر تثبيت البرنامج.'
# The tested versions of the libraries; where one does not exist for this system, any that fits.
"$VENV/bin/python3" -c 'import importlib.resources as r; print(r.files("osintpeek").joinpath("data/constraints.txt").read_text())' > "$TEMP/tested"
pip --upgrade -c "$TEMP/tested" "$TEMP/$WHEEL" || pip "$TEMP/$WHEEL" ||
    die 'The libraries could not be downloaded. Check the internet connection, then start this file again.' \
        'تعذر تنزيل المكتبات. تحقق من الإنترنت ثم شغّل هذا الملف من جديد.'
pip 'Pillow>=10,<14' || say 'Without Pillow, equal pictures are not recognised.' 'من دون Pillow لا تُقارَن الصور.'

# Without a screen (over SSH) the window is tested without showing it.
[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || export QT_QPA_PLATFORM=offscreen
window_works() { "$VENV/bin/osintpeek" --lang en ui --check >/dev/null 2>&1; }
missing() { # libraries that Qt or Chromium look for in vain
    find "$VENV" "$HOME/.cache/ms-playwright" \( -name 'libQt6WebEngineCore.so*' -o -name 'libqxcb.so' -o -name 'libqwayland*.so' \
        -o -name QtWebEngineProcess -o -name chrome-headless-shell -o -name headless_shell \) -type f 2>/dev/null |
        while read -r f; do ldd "$f" 2>/dev/null; done | sed -n 's/^[[:space:]]*\(lib[^ ]*\) => not found.*/\1/p' | sort -u
}
part_there() { "$VENV/bin/python3" -c "import $1" 2>/dev/null; }
if { [ "$RESTRICTED" ] && ! part_there PySide6.QtWebEngineWidgets; } || ! window_works; then
    if [ $LIBC = gnu ] && [ $MACHINE != other ]; then
        PART=50; say 'Downloading the window library (about 300 MB)...' 'تنزيل مكتبة النافذة (نحو 300 م.ب)...'
        pip 'PySide6>=6.6,<7' || say 'The window library could not be installed.' 'تعذر تثبيت مكتبة النافذة.'
    fi
fi
if [ $BROWSER = yes ] && [ $LIBC = gnu ] && [ $MACHINE != other ]; then
    PART=75; say 'Downloading a browser for blocked sites and screenshots (about 100 MB)...' \
        'تنزيل متصفح للمواقع المحجوبة ولقطات الشاشة (نحو 100 م.ب)...'
    pip 'playwright>=1.49,<2' && "$VENV/bin/python3" -m playwright install --only-shell chromium > "$TEMP/browser.log" 2>&1 ||
        { tail -n 5 "$TEMP/browser.log" 2>/dev/null
          say 'It could not be installed. Everything else works without it.' 'تعذر تثبيته. وكل ما سواه يعمل من دونه.'; }
fi
PART=88; say 'Downloading the list of sites (14 MB)...' 'تنزيل قائمة المواقع (14 م.ب)...'
"$VENV/bin/osintpeek" --lang $SPEAK sites update </dev/null ||
    say 'The full list could not be downloaded. The interface can do it later: Settings, Site list.' \
        'تعذر تنزيل القائمة الكاملة. يمكنك تنزيلها لاحقًا من الواجهة: الإعدادات، قائمة المواقع.'
LEFT=$(missing)
if [ "$LEFT" ]; then
    case $MANAGER in
        dnf|yum) admin "for one in$(capabilities "$LEFT"); do $MANAGER -y -q install \"\$one\"; done" ;;
        zypper) admin "for one in$(capabilities "$LEFT"); do zypper -q --non-interactive install \"\$one\"; done" ;;
    esac
    LEFT=$(missing)
    [ "$LEFT" ] && say "Libraries missing on this system: $(echo $LEFT)" "مكتبات ناقصة في هذا النظام: $(echo $LEFT)"
fi

# -- where it can be started --------------------------------------------------------------------
PART=95
step '4/4 Adding it to the applications menu, and testing...' '4/4 إضافته إلى قائمة التطبيقات وفحصه...'
# The first keeps itself working: a system update can replace the Python that this was made with.
cat > "$APP/start" <<'START'
#!/bin/sh
APP=$(dirname "$(readlink -f "$0")")
WORK=$HOME/osintpeek
[ -d "$HOME/usertrace/results" ] && [ ! -d "$WORK/results" ] && WORK=$HOME/usertrace
mkdir -p "$WORK" && cd "$WORK"
"$APP/venv/bin/python3" -c 'import osintpeek.ui' 2>/dev/null || sh "$APP/osintpeek-linux.run" --gui --packaged || exit 1
[ $# -gt 0 ] || set -- ui
exec "$APP/venv/bin/osintpeek" "$@"
START
cp "$0" "$APP/osintpeek-linux.run.new" && mv "$APP/osintpeek-linux.run.new" "$APP/osintpeek-linux.run"
chmod 755 "$APP/start" "$APP/osintpeek-linux.run"
if [ "$PACKAGED" ]; then :
elif [ -e "$LINK" ] && [ ! -L "$LINK" ]; then
    say "$LINK already exists and is left alone." "الملف $LINK موجود من قبل وتُرك كما هو."
else
    ln -sfn "$VENV/bin/osintpeek" "$LINK"
fi
[ "$PACKAGED" ] || (cd "$WORK" && "$VENV/bin/osintpeek" --lang $SPEAK ui --install-shortcut >/dev/null) ||
    say 'The menu entry could not be made.' 'تعذرت إضافته إلى القائمة.'
have update-desktop-database && update-desktop-database -q "$DATA/applications" 2>/dev/null

"$VENV/bin/osintpeek" --lang $SPEAK ui --check
WORKS=$?
if [ -f "$OLD/.usertrace-app" ] && [ ! -L "$OLD" ]; then
    # What was started by its full path, such as an AI program, goes on working through a link.
    rm -rf "$OLD" && ln -s "$APP" "$OLD"
    if grep -qs "$OLD/" "$DATA/applications/usertrace.desktop"; then
        rm -f "$DATA/applications/usertrace.desktop" "$DATA/icons/hicolor/scalable/apps/usertrace.svg"
    fi
    case $(readlink "$OLD_LINK" 2>/dev/null) in "$OLD"/*) ln -sfn "$VENV/bin/usertrace" "$OLD_LINK" ;; esac
fi
printf '%s\n' "$VERSION" > "$APP/version" # only now: the package starts again what was interrupted
close_bar
if [ "$PACKAGED" ]; then exit 0; fi
if [ $WORKS = 0 ]; then
    step "Done. Open OsintPeek from the applications menu." 'تم. افتح OsintPeek من قائمة التطبيقات.'
else
    step 'Installed. The window does not work here, so the interface opens in your web browser.' \
         'ثُبّت البرنامج. لا تعمل النافذة على هذا النظام، لذلك تُفتح الواجهة في متصفحك.'
fi
case ":$PATH:" in
    *":$HOME/.local/bin:"*) say 'In a terminal: osintpeek ui' 'من الطرفية: osintpeek ui' ;;
    *) say "In a terminal: $LINK ui" "من الطرفية: $LINK ui" ;;
esac
say "Searches are saved in: $WORK" "تُحفظ الأبحاث في: $WORK"
if [ "$DIALOGS$OPENED" ] && ask 'OsintPeek is installed. You find it in the applications menu. Open it now?' \
    'ثُبّت البرنامج، وتجده في قائمة التطبيقات. هل تريد فتحه الآن؟'; then
    OPENED='' # nothing more to read in that window
    setsid sh "$APP/start" >/dev/null 2>&1 </dev/null &
fi
exit 0
}
