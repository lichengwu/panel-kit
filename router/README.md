# router/ — 面板数据端点

九个只读 CGI + 一个写 CGI，跑在 iStoreOS / OpenWrt 上——八个只读的在主路由 `10.0.0.1`，`clashpanel.cgi`（读）和 `clashset.cgi`（写）在旁路由 `10.0.0.8`。它们存在的唯一理由是：**Companion 的内置能力做不出面板要显示的那几个值**——`jsonpath()` 只能取原始字段，ucode 的 `/` 又是整除，两边都格式化不出 `48.7M`。所以格式化放在路由侧，让 Companion 只负责搬运。

## 端点

| 端点 | 输入 | 输出 | 耗时 |
|---|---|---|---|
| `netpanel.cgi` | 无 | 30+ 个扁平上屏字段（`down`/`up`/`lan`/`lat_lan`/`lat_gh`/`cpu`/`temp`/`t1_name`…） | ~64ms |
| `netstat.cgi` | 无 | `sys`（cpu/load/mem/temp/uptime）+ `net`（conntrack/leases）+ **`rate`**（公网/内网两对速率，网口差分）+ `ifaces`（8 个网口 rx/tx/err/drop/carrier_changes/speed）+ `wan` + `ping`（gw/wan/lan/gh 四条） | ~40ms |
| `pingprobe.sh` | `<out> <count> <deadline> <host>` | 后台 ping 一次、原子写 JSON。**不是 CGI**，被 `netstat.uc` 拉起 | 最坏 `deadline` 秒 |
| `nlbw.cgi` | `?g=host\|mac\|ip\|proto` `&n=25` `&t=<filter>` | `total{rx,tx,rx_bps,tx_bps}` + `hosts[]`（含 `age`）+ `hosts_total` | ~30ms |
| `clashpanel.cgi` | 无（内部读 mihomo `127.0.0.1:9090`） | `status`/`mode`/`node`/`group`/`nodes`/`rules`/`down`/`up`/`conns`/`mem`/`total_*`/`version`/`ack`/`ack_age` + `n00..n39` 定长 40 槽（`_name`/`_ms`/`_cost`/`_cur`/`_alive`） | ~90ms（6 次本地 API） |
| `clashset.cgi` | `?i=<0..39>&k=<PANEL_WRITE_KEY>`（写，需口令） | 切完之后**原样吐一遍** `clashpanel.cgi` 的全文 | ~150ms（1 次写 + 6 次读） |
| `pvepanel.cgi` | 无（内部打 PVE API，令牌在 `/etc/pve-panel.conf`） | 集群压成一份扁平 JSON：5 个 `n*` 节点槽（`_name`/`_cpu`/`_mem`/`_up`）+ 8 个 `v*` 虚拟机槽 + 存储 / IO 汇总 | ~29ms |
| `hapanel.cgi` | 无（内部打 HA `/api/template`，令牌在 `/etc/ha-panel.conf`） | 灯 12 路（`l0..l11` 的 `_name`/`_room`/`_on`/`_pct`/`_dim`）+ 房间 9 间（`r0..r8` 的 `_name`/`_temp`/`_hum`/`_on`/`_total`）+ 门窗 11 枚 `d0..d10` + 汇总（`lights_on`/`temp_hi`/`pm25`/`ac1`/`pur_on`/`blast`…）共 44 字段 | ~24ms |
| `haact.cgi` | `?act=screenoff&k=<PANEL_WRITE_KEY>`（写，需口令；act 白名单） | 调一次 HA 服务（当前仅 screenoff 关两盏灯），回 `{ok,act,n,code}` | ~30ms |
| `naspanel.cgi` | 无（内部打 DSM 只读 API，凭据在 `/etc/nas-panel.conf`；fnOS 走 **SSH 免密**跑 `~/.local/bin/fnos-collector.sh`，不依赖 glances） | 群晖（cpu/mem/temp/网络 up+down/卷用量/SMART）+ fnOS（cpu/mem/temp/RAID mdstat）扁平字段 | ~7s |
| `syspanel.cgi` | 无（内部探活其余 CGI 端点与下游服务，全只读） | 端点健康（活/应答耗时）+ 下游连通性（PVE/fnOS/群晖/旁路由/HA）+ 路由自身 load/内存/温度/时长 | ~2s |

`netpanel.cgi` 内部调上面两个再合并，面板侧只需要一次请求。`clashset.cgi` 复用 `clashpanel.uc` 渲染，所以"切"和"刷新"是**同一个请求**——拆成两次的话，中间失败会留下"切成功但屏幕还显示旧节点"，人会以为没切上再点一次。

`hapanel.cgi` 与另外两个不同：**格式化和统计都在 HA 侧做完**。一次 `POST /api/template` 把 Jinja 跑完（1311 个实体 2.8ms），"亮着几盏灯""哪间最热"这种需要数组和排序的判断写在模板里；ucode 只做字段整形。理由同上——Companion 的表达式没有数组、没有排序、没有求和。也因为它便宜，这一条跑 **5 秒**（开关灯要跟手），不是 15 秒。

## 为什么写操作是一个 GET

Companion 的 generic-http 连接只封装了 `get` 一个动作，没有 `put`/`post`。同时按**下标**切而不是按名字切：节点名里有中文和冒号（`日本-TY-3-2-流量倍率:0.6`），要 urlencode，而 Companion 的表达式沙箱**没有** urlencode。所以面板只发 `?i=12`，名字到成员的映射在路由器本机完成。

语义上不幂等也无害——同一个下标点两次结果一样；从面板侧看只是"再来一次"。真正的兜底是列表第 1 格永远是 `AUTO`。

## `ack` / `ack_age` 是什么

`clashset.cgi` 写完会把 `{"ok":1,"name":"…","ts":…}` 落到 `/tmp/clashset.ack`。`clashpanel.cgi` 每次读这个文件，算出距今天几秒，一起吐出去。面板侧用一行表达式 `((ack_age) < 60) ? (ack) : 'mihomo'` 让状态格的副行在 60 秒内显示"已切 JP-TY-3-2"，之后自动退回 `mihomo`。

为什么借状态格：面板上没有别的地方能放"刚发生的事"，而状态格本来就是回答"现在什么情况"的位置。`/tmp` 关掉路由器就没了，这个语义刚好——没人需要知道十分钟前切过什么。

## 文件对照

```
nlbw.cgi     -> /www/cgi-bin/nlbw.cgi       sh CGI，拼 QUERY_STRING 后调 ucode
report.uc    -> /usr/share/nlbw/report.uc   解析 nlbwmon JSON，算速率，过滤 PPPoE 伪主机
netstat.cgi  -> /www/cgi-bin/netstat.cgi    sh CGI
netstat.uc   -> /usr/share/nlbw/netstat.uc  读 /proc + ubus，跨请求差分算 CPU
netpanel.cgi -> /www/cgi-bin/netpanel.cgi   sh CGI，串两个端点
netpanel.uc  -> /usr/share/nlbw/netpanel.uc 扁平化 + 单位格式化 + Top8 + 主机名折行
pvepanel.cgi -> /www/cgi-bin/pvepanel.cgi   sh CGI（令牌 /etc/pve-panel.conf，600）
pvepanel.uc  -> /usr/share/pve/pvepanel.uc  PVE API → 5 节点 / 8 虚拟机槽
hapanel.cgi  -> /www/cgi-bin/hapanel.cgi    sh CGI（令牌 /etc/ha-panel.conf，600）
hapanel.uc   -> /usr/share/ha/hapanel.uc    一次模板渲染 → 44 个扁平字段
naspanel.cgi -> /www/cgi-bin/naspanel.cgi   sh CGI（凭据 /etc/nas-panel.conf，600）
naspanel.uc  -> /usr/share/nas/naspanel.uc  DSM API + fnOS over SSH → 扁平字段
syspanel.cgi -> /www/cgi-bin/syspanel.cgi   sh CGI
syspanel.uc  -> /usr/share/sys/syspanel.uc  数据链自检端点
superuser.json -> /usr/share/rpcd/acl.d/    ACL 补丁，见下

clashpanel.cgi -> /www/cgi-bin/clashpanel.cgi   旁路由；sh CGI
clashpanel.uc  -> /usr/share/nlbw/clashpanel.uc 旁路由；合并 mihomo 四个端点 + 速率差分 + 40 槽节点铺平
clashset.cgi   -> /www/cgi-bin/clashset.cgi     旁路由；sh CGI
clashset.uc    -> /usr/share/nlbw/clashset.uc   旁路由；PUT /proxies/Proxy 切成员 + 写 ack
```

部署：

```sh
./deploy-clash.sh               # 旁路由：clashpanel + clashset（两个都装）
```

两个令牌文件**不由脚本生成**，因为它们的值只能各在创建时看见一次：

```
/etc/pve-panel.conf   PVE_TOKEN=PVEAPIToken=companion@pve!panel=<uuid>    600
/etc/ha-panel.conf    HA_TOKEN=<long-lived access token>                  600
/etc/nas-panel.conf   DSM_HOST/DSM_PORT/DSM_USER/DSM_PASS（示例 nas-panel.conf.example）
```

缺文件不会报错，端点会退化成一份"全 OFFLINE"的响应（面板照样画得出来，
每一格写 `–`），所以 `deploy.sh` 最后会单独打印这两个文件在不在。

## superuser.json 为什么在这儿

iStoreOS 的 `/usr/share/rpcd/acl.d/` 有 31 个 ACL 文件，**独缺 `superuser.json`**。结果 root 在 ubus 上只有 18 个对象的权限、没有 `*` 通配，`ubus list *` 返回 `-32002`。

FaserF 的 HA `openwrt` 集成把所有非零返回一律当成 session 失效，于是报「密码错误」。实际情况是**密码完全正确，只是 ACL 缺了一块**。补上这个文件 + 重启 rpcd，设备下拉从 0 变成 77 个，配置流程一次走通。

所以它不是"顺手带的配置"，是这个仓库能工作的前提之一，必须跟端点一起部署。

**只读授权**：这份 ACL 只给 `read`（ubus/uci/file 读），不给任何 write/uci 写/file 写。
面板链路只读 ubus（`getHostHints` / `network.interface.wan status`），最小授权即可，
不扩大 root 会话的攻击面。

## 速率怎么算的（v42 起改口径）

**面板上的上下行量的是网口，不是 nlbwmon。**

   公网  = pppoe-wan 的 rx/tx 计数器跨请求差分
   内网  = Σ(LAN 物理口 tx 差分) − 公网下行      （只有一个数，没有上下行）

两个都跟路由器后台同源。老的 nlbwmon 按主机加总漏掉路由器自己（Docker/NTP/
DNS/Tailscale），也混进内网互传，所以和后台永远对不上——2026-11-15 实测面板
16.6 Mbps 而 WAN 口 25.1～49.3 Mbps，在路由上 `wget` 一个 15MB 文件时
nlbwmon 只 +81KB。

三个必须记住的坑（都实测踩过，细节见 `docs/框架-面板即代码.md` §5.20）：

1. **`br-lan` 的计数器不统计转发帧。** 500MB 内网传输，`eth5` tx +552MB 而
   `br-lan` 只 +4.3MB。要按物理口求和，不能读桥。
2. **改了计数器口径要把 `/tmp/netstat.rate.json` 整份丢掉**（`RATE_VER`），
   否则旧快照污染一次差分，屏上一秒几十 Gbps。
3. **`SPARK_MAX` 是 bit/s 不是 B/s。** 写成 419430400 等于 400Mbps 上限，
   内网跑到 1.3Gbps 时每个采样都被当垃圾过滤，数字卡住不动。

`nlbwmon` 仍然给 Top 榜（`t1..t8`）用——那个本来就该按主机算。

## 速率怎么算的（nlbwmon，Top 榜仍然用这套）

`nlbwmon` 的计数器 5 分钟才落盘（`commit_interval=5m`，见下），如果直接读两次做差，会得到 0 或尖峰。`report.uc` 的做法：

- 记住每个 host 上次的 `[rx, tx, ts]` 到 `/tmp/nlbw.rate.<group>.json`
- 计数器**变了**：按实际流逝时间算平均速率（`span >= 20s` 才采信）
- 计数器**没变**：沿用上次的速率，并记 `age` 秒数，让面板可以置灰表示"这是旧值"
- 新 host：速率记 0，等下一次

## ucode 坑（都踩过，改代码前先看）

| 坑 | 现象 | 解法 |
|---|---|---|
| `+` 只解析整数 | `+"0.72"` → NaN | 手写 `dec()` 十进制定点解析 |
| `/` 是整除 | `72/100 = 0` | 格式化全走整数乘除 |
| busybox `sleep` 不吃小数 | `sleep 0.25` → invalid | CPU 改**跨请求差分**（5s 间隔反而更准） |
| 正则不支持 `(?:...)` | Repetition not preceded by valid expression | 弃正则 |
| `localtime()` 返回对象且无 `strftime` | `lt[0]` = nil → `00:00:00` | 用 `lt.hour/min/sec` 手工拼 |
| `join(sep, arr)` 参数顺序**和 JS 相反** | `join(rest, '-')` → **静默返回 `null`**，节点名只剩区域码 | 记牢 `join('-', rest)`；数组在先会报错，反过来不报 |
| `length()` 数**字节**不是字符 | `length('节点 11-20')` = 21（5×3+6），按字数算的宽度预算全错 | 中文按 3 字节估，或用 `length()` 前先转 ASCII |
| 变量不能叫 `keys` | `Can't access lexical declaration 'keys' before initialization` | 改名（本项目用 `ek`），同理别叫 `length`/`match` |
| 惰性正则 `^(.*?)-?X` 会吃掉分隔符 | 解析出 `HK-1-` 尾部残留 `-` | 用贪婪 `^(.*)-X` + 循环剥尾 `-` |

另外：**iStoreOS 上没有 `timeout` 命令**。包 ubus 必须用 `ubus -t 1`，否则 WAN IP 永远是空。

## 两个刻意的参数

- **`commit_interval=5m`**（不是 1m）。根盘是 USB 无 TRIM，缩短会加速磨损。代价是速率慢半拍。
- **netdata 的 19999 不动**。内网环境，风险可接受，换秒级波形不值这个复杂度。

## 已知边界

集成（FaserF `openwrt`）**不给**接口吞吐、per-device 流量、conntrack、latency/packet_loss——diagnostics 只有 16 个 key。所以这几项只能靠本目录的 CGI 和 netdata。per-device 代理流量要走旁路由的 mihomo `/connections`，主路由看不到。

mihomo 的 `secret` 由 `clashpanel.uc` / `clashset.uc` 在运行时从 `/etc/openclash/config.yaml` 读取，**不写死在代码里**。读不到给空串（mihomo 未设 secret 时不需要 Authorization）。

## 凭据与写端点安全（2026-12 加固）

- **凭据不进 argv/URL**：HA/PVE/DSM/Clash 令牌经 `mktemp`（0600）写的 curl `-K` 配置文件传递，调用后立即 unlink——路由器上任何本地进程 `ps` 都看不到。DSM 登录走 POST + `--data-urlencode`，密码不进 URL。
- **写端点要口令**：`clashset.cgi` / `haact.cgi` 校验 `?k=` 与 `/etc/panel-kit.conf` 的 `PANEL_WRITE_KEY`；未配置时拒绝（fail-closed）。面板侧从 `site.json` `router.write_key` 读同一个值（`openssl rand -hex 16` 生成）。GET 写 + 无 CORS 通配，挡浏览器跨域触发。
- **无 CORS 通配**：所有 CGI 不再发 `Access-Control-Allow-Origin: *`，任意网页不能跨域读家庭状态（门窗/有人/MAC/节点名单）。
- **TLS 钉扎**：PVE 可配 `PVE_PIN`、DSM 可配 `DSM_SCHEME=https`+`DSM_PIN`（base64 sha256 SPKI）钉扎自签证书，取代盲信 `-k`。
