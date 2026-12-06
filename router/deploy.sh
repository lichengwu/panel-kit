#!/bin/sh
# Deploy the panel data endpoints to an iStoreOS / OpenWrt router.
#
# This script is the recovery path: a firmware reflash wipes /www and
# /usr/share, and with them the CGI endpoints (nlbw / netstat / netpanel /
# netpanel / pvepanel / hapanel) and the rpcd ACL patch that the Home
# Assistant integration needs. Run this and the panel is fed again.
# Idempotent -- safe to re-run after editing any .uc file.
#
#   ./deploy.sh                      # default host 10.0.0.x
#   ROUTER=10.0.0.x ./deploy.sh  # side router
#
# Requires: root SSH key auth to the router (no password prompt).
set -eu

ROUTER="${ROUTER:?设 ROUTER（主路由地址）}"
SSH_OPTS="-o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new"
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

say() { printf '\033[1;36m==> %s\033[0m\n' "$*"; }
ok()  { printf '\033[1;32m  OK %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m  FAIL %s\033[0m\n' "$*" >&2; exit 1; }

ssh_r() { ssh $SSH_OPTS "root@$ROUTER" "$@"; }
scp_r() { scp -q $SSH_OPTS "$@" "root@$ROUTER:/tmp/"; }

say "1/4 reachability ($ROUTER)"
ssh_r 'echo ok' >/dev/null 2>&1 || die "cannot ssh to root@$ROUTER"
ok "ssh works"

say "2/4 push files"
for f in nlbw.cgi netstat.cgi netpanel.cgi report.uc netstat.uc netpanel.uc \
         pingprobe.sh pvepanel.cgi pvepanel.uc hapanel.cgi hapanel.uc \
         haact.cgi haact.uc \
         naspanel.cgi naspanel.uc \
         syspanel.cgi syspanel.uc superuser.json; do
    scp_r "$HERE/$f"
done
ok "20 files staged in /tmp"

say "3/4 install"
ssh_r '
set -eu
mkdir -p /usr/share/nlbw /usr/share/pve /usr/share/ha /usr/share/nas /usr/share/sys /www/cgi-bin
for c in nlbw netstat netpanel pvepanel hapanel haact naspanel syspanel; do
    cp /tmp/$c.cgi /www/cgi-bin/$c.cgi
    chmod 755 /www/cgi-bin/$c.cgi
done
for u in report netstat netpanel; do
    cp /tmp/$u.uc /usr/share/nlbw/$u.uc
    chmod 644 /usr/share/nlbw/$u.uc
done
# pingprobe.sh 是被 netstat.uc 用 `sh` 拉起的（不是 CGI），放在 ucode 旁边：
# 它和 netstat.uc 是同一件事的两半，分开部署迟早出现"新 uc 配旧 sh"。
cp /tmp/pingprobe.sh /usr/share/nlbw/pingprobe.sh
chmod 755 /usr/share/nlbw/pingprobe.sh
cp /tmp/pvepanel.uc /usr/share/pve/pvepanel.uc
chmod 644 /usr/share/pve/pvepanel.uc
cp /tmp/hapanel.uc /usr/share/ha/hapanel.uc
chmod 644 /usr/share/ha/hapanel.uc
# haact.uc 是 hapanel 的"写"半边：同一个目录、同一个令牌，分开部署会
# 出现"读得到、写不到"——那正好是最难查的一类。
cp /tmp/haact.uc /usr/share/ha/haact.uc
chmod 644 /usr/share/ha/haact.uc
cp /tmp/naspanel.uc /usr/share/nas/naspanel.uc
chmod 644 /usr/share/nas/naspanel.uc
cp /tmp/syspanel.uc /usr/share/sys/syspanel.uc
chmod 644 /usr/share/sys/syspanel.uc
# rpcd ACL patch: without it root has no "*" ubus grant, and the HA
# integration reads the resulting -32002 as "invalid session" (i.e. a
# wrong password). Keep it alongside the endpoints it unblocks.
cp /tmp/superuser.json /usr/share/rpcd/acl.d/superuser.json
chmod 644 /usr/share/rpcd/acl.d/superuser.json
/etc/init.d/rpcd restart >/dev/null 2>&1 || true
rm -f /tmp/nlbw.cgi /tmp/netstat.cgi /tmp/netpanel.cgi \
      /tmp/report.uc /tmp/netstat.uc /tmp/netpanel.uc /tmp/pingprobe.sh \
      /tmp/pvepanel.cgi /tmp/pvepanel.uc \
      /tmp/hapanel.cgi /tmp/hapanel.uc /tmp/haact.cgi /tmp/haact.uc \
      /tmp/naspanel.cgi /tmp/naspanel.uc \
      /tmp/syspanel.cgi /tmp/syspanel.uc /tmp/superuser.json
' || die "install step failed"
ok "installed + rpcd restarted"

say "4/4 verify"
ssh_r 'sleep 1
for u in "nlbw.cgi?g=host&n=5" "netstat.cgi" "netpanel.cgi" "pvepanel.cgi" "hapanel.cgi" "naspanel.cgi" "syspanel.cgi" "haact.cgi?act=none"; do
    code=$(curl -s -o /dev/null -w "%{http_code}" -m 8 "http://127.0.0.1/cgi-bin/$u")
    printf "  %-28s HTTP %s\n" "$u" "$code"
done'
echo
echo "Panel feed: http://$ROUTER/cgi-bin/netpanel.cgi"
echo "PVE feed:   http://$ROUTER/cgi-bin/pvepanel.cgi"
echo "HA feed:    http://$ROUTER/cgi-bin/hapanel.cgi"
echo "NAS feed:   http://$ROUTER/cgi-bin/naspanel.cgi"
echo "Sys feed:   http://$ROUTER/cgi-bin/syspanel.cgi"
