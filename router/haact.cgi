#!/bin/sh
# Write-side counterpart of hapanel.cgi: run one whitelisted HA service call.
# 令牌在 /etc/ha-panel.conf（600），不在这里 —— 这个文件会进版本库。
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'
ucode /usr/share/ha/haact.uc 2>/dev/null
