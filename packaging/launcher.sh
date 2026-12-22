#!/bin/sh
# /usr/bin/osintpeek of the .deb and .rpm packages. The first start, and the first one after an
# update, prepares the program in the user's own folder and shows a progress window meanwhile.
APP=${XDG_DATA_HOME:-$HOME/.local/share}/osintpeek-app
if [ "$(cat "$APP/version" 2>/dev/null)" != '@VERSION@' ]; then
    how=--gui
    [ -t 0 ] && [ $# -gt 0 ] && how=''
    sh /usr/share/osintpeek/osintpeek-linux.run --packaged $how || exit 1
fi
[ $# -gt 0 ] && exec "$APP/venv/bin/osintpeek" "$@" # keeps the folder of the terminal
exec sh "$APP/start"
