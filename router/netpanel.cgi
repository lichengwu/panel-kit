#!/bin/sh
# Flattened NET panel payload: one HTTP call, every field pre-formatted.
D=/tmp/netpanel.$$
curl -s -m 3 "http://127.0.0.1/cgi-bin/nlbw.cgi?g=host&n=8"  > "$D.t" 2>/dev/null
curl -s -m 3 "http://127.0.0.1/cgi-bin/netstat.cgi"            > "$D.s" 2>/dev/null
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'
ucode /usr/share/nlbw/netpanel.uc "$D.t" "$D.s" 2>/dev/null
rm -f "$D.t" "$D.s"
