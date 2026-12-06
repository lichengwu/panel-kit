#!/bin/sh
#
# nlbw.cgi - read-only JSON view of nlbwmon per-host accounting.
#   g=host|mac|ip|proto   (default host)
#   t=YYYY-MM-DD          (default current period)
#   n=<top N>             (default 25, 0 = all)
#
G=host; T=""; N=25
_IFS=$IFS; IFS='&'
for kv in $QUERY_STRING; do
	case "$kv" in
		g=*) G=${kv#g=} ;;
		t=*) T=${kv#t=} ;;
		n=*) N=${kv#n=} ;;
	esac
done
IFS=$_IFS

case "$G" in host|mac|ip|proto) ;; *) G=host ;; esac
case "$T" in
	[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) T="-t $T" ;;
	*) T="" ;;
esac

RAW=/tmp/nlbw.raw.$$
HINTS=/tmp/nlbw.hints.$$

ubus call luci-rpc getHostHints > "$HINTS" 2>/dev/null
nlbw -c json -s, -g "$G" $T > "$RAW" 2>/dev/null

printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'

ucode /usr/share/nlbw/report.uc "$G" "$RAW" "$HINTS" "$N" 2>/dev/null

rm -f "$RAW" "$HINTS"
