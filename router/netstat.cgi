#!/bin/sh
# System + interface snapshot for the StreamDock NET page. Read-only, no args.
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'
ucode /usr/share/nlbw/netstat.uc 2>/dev/null
