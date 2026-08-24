#!/bin/sh

# This file must be sourced by /etc/profile.  Mirror the interactive UART
# console's stdout and stderr to the framebuffer console without touching
# stdin: commands are still entered through UART0/ttyS0.

[ -n "${PS1:-}" ] || return 0

current_tty="$(tty 2>/dev/null)"
case "$current_tty" in
    /dev/ttyS0 | /dev/console)
        ;;
    *)
        return 0
        ;;
esac

[ "${UART_SCREEN_MIRROR_ACTIVE:-0}" = "0" ] || return 0
[ -c /dev/tty1 ] || return 0

UART_SCREEN_MIRROR_ACTIVE=1
UART_SCREEN_MIRROR_FIFO="/tmp/uart-screen-mirror.$$.fifo"
export UART_SCREEN_MIRROR_ACTIVE UART_SCREEN_MIRROR_FIFO

# VGA8x16 on a 480x272 framebuffer gives exactly 60 columns by 17 rows.
export TERM=linux
stty rows 17 cols 60 2>/dev/null || true
stty -F /dev/tty1 rows 17 cols 60 2>/dev/null || true

# Compact 16-colour BusyBox ash prompt for the 60-column LCD.  The \[ and \]
# markers keep the line editor from counting ANSI escape bytes as visible text.
PS1='\[\e[1;32m\]\u@\h\[\e[0m\]:\[\e[1;34m\]\w\[\e[0m\] \[\e[1;31m\]#\[\e[0m\] '
export PS1

umask 077
rm -f "$UART_SCREEN_MIRROR_FIFO"
mkfifo "$UART_SCREEN_MIRROR_FIFO" || return 0

# fd 3 keeps the original UART stdout. tee writes one copy to tty1 and its
# normal stdout back to UART. Opening tee in the background lets the shell
# connect the FIFO's write side immediately afterwards.
exec 3>&1
tee /dev/tty1 <"$UART_SCREEN_MIRROR_FIFO" >&3 &
exec 3>&-

trap 'rm -f "$UART_SCREEN_MIRROR_FIFO"' 0
exec >"$UART_SCREEN_MIRROR_FIFO" 2>&1

# stdout is now a FIFO, so ls cannot obtain terminal geometry with ioctl() and
# --color=auto deliberately turns colour off.  Force the known LCD geometry
# and terminal-oriented output format.
export COLUMNS=60
export LINES=17
alias ls='ls -C --color=always'
alias ll='ls -alFC --color=always'

printf '\033[1;36m[DXXDX]\033[0m UART -> LCD  '
printf '\033[2;37m60x17 / ANSI 16-colour\033[0m\n'
