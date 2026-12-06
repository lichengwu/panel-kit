#!/bin/sh
# Self-check payload: endpoint liveness + router health + downstream probes.
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'
ucode /usr/share/sys/syspanel.uc 2>/dev/null
