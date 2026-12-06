#!/bin/sh
# NAS panel payload: Synology DSM (read-only API) + fnOS (Glances via SSH).
# 凭证在 /etc/nas-panel.conf（600），不在这里 —— 这个文件会进版本库。
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'
ucode /usr/share/nas/naspanel.uc 2>/dev/null
