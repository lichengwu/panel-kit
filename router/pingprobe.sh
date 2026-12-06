#!/bin/sh
# pingprobe.sh — 后台 ping 一次，把结果原子地写成一个 JSON 文件。
#
#   pingprobe.sh <out.json> <count> <deadline-sec> <host>
#
# 存在的理由：面板要一条「到 github.com 的延迟」，而这个目标常年 20–66%
# 丢包，busybox 的 ping 在丢包时最坏要熬满 -W 加上整轮间隔（实测 -c3 是
# 2 秒、-c5 是 4 秒）。netstat.uc 是同步 CGI，netpanel.cgi 又用 curl -m 3
# 拉它——同步探一次就等于每 20 秒把整页打成 OFFLINE 一次。
#
# 所以拆出来单独跑：netstat.uc 只读上一次的结果并顺手起一个新进程，
# 本脚本负责真正等那几秒，然后 mv 到位（同一文件系统上的 rename 是原子的，
# 读的一侧不会读到写了一半的 JSON）。
#
# 退出码永远 0：这是一条只写文件的探针，失败也要留下"失败了"的记录，
# 而不是让调用方从"文件没更新"去猜。
set -u

OUT="$1"
CNT="${2:-3}"
DEADLINE="${3:-2}"
HOST="$4"

TMP="$OUT.$$"

# -W 1：等第一个响应最多 1 秒；-w：整轮硬截止。两个都要，不然丢包时
# busybox 会一直等到 CNT 个包各自的 -W 结束（-c5 就是 5 秒以上）。
RAW=$(ping -c "$CNT" -W 1 -w "$DEADLINE" "$HOST" 2>&1)

# "5 packets transmitted, 4 packets received, 20% packet loss"
LOSS=$(echo "$RAW" | sed -n 's/.*, \([0-9]*\)% packet loss.*/\1/p' | head -1)
# "round-trip min/avg/max = 73.9/74.5/74.8 ms" -> 74.5
RTT=$(echo "$RAW" | sed -n 's|.*round-trip min/avg/max = [0-9.]*/\([0-9.]*\)/.*|\1|p' | head -1)

# 一个包都没回：loss=100 且没有 rtt。rtt 写 -1 让面板侧一眼看出"没测到"，
# 而不是把 0 当成"极快"。
[ -n "$LOSS" ] || LOSS=100
[ -n "$RTT" ] || RTT=-1

printf '{"t":%s,"rtt":%s,"loss":%s}\n' "$(date +%s)" "$RTT" "$LOSS" > "$TMP" \
	&& mv "$TMP" "$OUT"
rm -f "$TMP" 2>/dev/null
exit 0