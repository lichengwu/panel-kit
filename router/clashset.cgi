#!/bin/sh
# Switch the Proxy group's exit node, then hand back the refreshed panel payload.
#
#   GET /cgi-bin/clashset.cgi?i=11
#
# 一次请求做两件事，是刻意的：面板侧只有一个 http 动作（Companion 的
# generic-http 只封装了 get），如果"切换"和"刷新"分成两次请求，中间那次
# 失败就会留下"切换成功了但屏幕还显示旧节点"的状态——用户会以为没切成功，
# 再点一次。
#
# 返回体就是 clashpanel.cgi 的那份 JSON，额外带 ack / ack_age 两个字段，
# 面板靠它们判断这次到底成没成。
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'

# 先切。它自己的输出（{"ok":1,...}）已经写进 /tmp/clashset.ack，这里不转发。
ucode /usr/share/nlbw/clashset.uc >/dev/null 2>&1

# 再吐刷新后的整份数据（里面会带上刚才那次切换的 ack）。
ucode /usr/share/nlbw/clashpanel.uc 2>/dev/null
