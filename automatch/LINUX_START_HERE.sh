#!/bin/sh
# LINUX_START_HERE: installs the wizard's own prerequisites (python3, its
# window toolkit, curl) via apt, then hands off to start.py. POSIX sh on purpose: this runs before
# anything else exists, so it can't assume bash.
cd "$(dirname "$0")/project_files" || exit 1

# started by a click, the terminal closes as soon as this ends: wait, so the last
# messages can be read
finish() {
    if [ -t 0 ]; then
        printf '\npress Enter to close this '
        read -r _
    fi
    exit "$1"
}

need=""
command -v python3 >/dev/null || need=" python3"
command -v curl    >/dev/null || need="$need curl"
python3 -c "import tkinter" 2>/dev/null || need="$need python3-tk"

if [ -n "$need" ]; then
    if command -v apt >/dev/null || command -v apt-get >/dev/null; then
        apt="apt"; command -v apt >/dev/null || apt="apt-get"
        echo "installing$need (asks for your password)"
        sudo "$apt" update        # a fresh system may not have its package list yet
        sudo "$apt" install -y $need || finish 1
    else
        echo "install$need with your package manager, then open this file again"
        finish 1
    fi
fi

python3 start.py "$@"
finish $?
