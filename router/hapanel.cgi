#!/bin/sh
# Flattened Home Assistant panel payload: one template render, every field
# pre-formatted for a 112px key.
# 令牌在 /etc/ha-panel.conf（600），不在这里 —— 这个文件会进版本库。
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'
ucode /usr/share/ha/hapanel.uc 2>/dev/null
