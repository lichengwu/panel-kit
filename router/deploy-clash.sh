#!/bin/sh
# Deploy the OpenClash data endpoint to the side router (10.0.0.x).
#
# 和 deploy.sh 分开，是因为它们装在不同机器上：
#   deploy.sh         主路由 10.0.0.x —— 流量/主机/硬件（nlbwmon + /proc）
#   deploy-clash.sh   旁路由 10.0.0.x —— OpenClash（mihomo REST）
# 混在一个脚本里会让"只想改一边"变成"两边都动"，而路由器不是随手能重启的东西。
#
# 前置：旁路由上 OpenClash 已开，且 external-controller 监听 0.0.0.0:9090。
# mihomo 的 secret 由 clashpanel.uc/clashset.uc 运行时从 /etc/openclash/config.yaml
# 读（不写死在代码里）；写端点 clashset.cgi 另需 /etc/panel-kit.conf 的
# PANEL_WRITE_KEY（与面板机 site.json router.write_key 一致），不配则拒绝。
#
#   ./deploy-clash.sh
#   CLASH_HOST=10.0.0.x ./deploy-clash.sh
set -eu

ROUTER="${CLASH_HOST:?设 CLASH_HOST（旁路由地址）}"
SSH_OPTS="-o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new"
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

say() { printf '\033[1;36m==> %s\033[0m\n' "$*"; }
ok()  { printf '\033[1;32m  OK %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m  FAIL %s\033[0m\n' "$*" >&2; exit 1; }

say "1/3 reachability ($ROUTER)"
ssh $SSH_OPTS "root@$ROUTER" 'echo ok' >/dev/null 2>&1 || die "cannot ssh to root@$ROUTER"
ok "ssh works"

say "2/3 push + install"
scp -q $SSH_OPTS "$HERE/clashpanel.uc" "$HERE/clashpanel.cgi" \
                "$HERE/clashset.uc" "$HERE/clashset.cgi" "root@$ROUTER:/tmp/"
ssh $SSH_OPTS "root@$ROUTER" '
set -eu
mkdir -p /usr/share/nlbw
cp /tmp/clashpanel.uc /usr/share/nlbw/clashpanel.uc
cp /tmp/clashset.uc   /usr/share/nlbw/clashset.uc
chmod 644 /usr/share/nlbw/clashpanel.uc /usr/share/nlbw/clashset.uc
cp /tmp/clashpanel.cgi /www/cgi-bin/clashpanel.cgi
cp /tmp/clashset.cgi   /www/cgi-bin/clashset.cgi
chmod 755 /www/cgi-bin/clashpanel.cgi /www/cgi-bin/clashset.cgi
rm -f /tmp/clashpanel.uc /tmp/clashpanel.cgi /tmp/clashset.uc /tmp/clashset.cgi
sleep 1
curl -s -o /dev/null -w "  self-check panel HTTP %{http_code}\n" -m 8 http://127.0.0.1/cgi-bin/clashpanel.cgi
'
ok "installed"

say "3/3 payload"
curl --noproxy '*' -s -m 8 "http://$ROUTER/cgi-bin/clashpanel.cgi" | head -3
echo
echo "Panel feed: http://$ROUTER/cgi-bin/clashpanel.cgi"
echo "注意：第一次调用没有差分基线，速率会是 0；调用两次之后才有值。"
