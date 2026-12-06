#!/bin/sh
# Flattened PVE panel payload: one API call, every field pre-formatted.
# 令牌在 /etc/pve-panel.conf（600），不在这里 —— 这个文件会进版本库。
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'
ucode /usr/share/pve/pvepanel.uc 2>/dev/null
