#!/bin/sh
# Flattened OpenClash payload: one HTTP call, every field pre-formatted.
# 与 netpanel.cgi 同样的形状：只回一行 JSON，格式化全部在 .uc 里做。
printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store\r\n'
printf '\r\n'
ucode /usr/share/nlbw/clashpanel.uc 2>/dev/null
