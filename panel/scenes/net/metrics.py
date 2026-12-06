"""net 场景的指标注册表（从 core/status.py 搬来，v65 去场景化）。

内核只留 Metric 数据类和分级算法；具体门槛属于场景。
"""
from panel.core.status import Metric, OK, WARN, ERR

METRICS = (
    # --- 路由器 -------------------------------------------------------
    Metric("net", "cpu", 60, 85),
    Metric("net", "mem", 70, 90),
    Metric("net", "conns_pct", 70, 90),
    Metric("net", "temp", 65, 75, words=("偏热", "过热")),
    # 内网：到 NAS 正常 0.2–0.5ms。3ms 就算慢了（说明绕了旁路由或者
    # 有设备漫游到无线），20ms 基本是"不该走这条道"。
    Metric("net", "lat_lan", 3, 20, words=("偏慢", "很慢")),
    # GitHub：**门槛不能按内网那把尺子定**。这条线平时 75ms、晚高峰
    # 100–120ms、丢包 20–66% 是常态。用 60ms 当"偏慢"线的话，屏上永远
    # 是黄的，然后人就学会无视黄色（这正是 METRICS 阈值要避免的失败）。
    # 150 / 250 只标"今天特别差"和"基本不通"。
    Metric("net", "lat_gh", 150, 250, words=("偏慢", "很慢")),
    # 丢包：内网丢一个包就是真出事（同网段，不该丢），公网那条按 GitHub
    # 自己的基线算——它本来就在丢，所以门槛定 30/70，只报"丢得离谱"。
    Metric("net", "loss_lan", 1, 5, words=("偶发", "严重"), needs=("lat_lan",)),
    # GitHub 丢包**永远不染色**：这是这条线的常态（实测在 0% 和 66% 之间
    # 来回跳，一分钟一个样），不是"出事了"。门槛定到够不着，只留判词；
    # 染色交给 `lat_gh`（150/250），那个真涨上去才算堵。
    #
    # 这一条是 v43 上机一小时后加的：第一版写 30/70，结果一个晚高峰的
    # 丢包就把整页指纹改掉、重启面板——和 `mac.ct` 是同一类错。
    Metric("net", "loss_gh", 101, 102, words=("偶发", "严重"), needs=("lat_gh",)),
    # v42 起下面两条不再上屏（NET 页换成了内网 / GitHub 两条），但**不能删**：
    # 首页网络格的副行、以及 `home_sub()` 还在读 `lat_wan`。指标删了，
    # `Status` 就不再为它算档位，`ctx.tone("net","lat_wan")` 会静默返回正常
    # ——那种"看起来没坏"的失效最难查。留着，等首页那格改口径时一起动。
    Metric("net", "lat_wan", 60, 120, words=("偏慢", "很慢")),
    Metric("net", "loss_wan", 1, 5, words=("偶发", "严重"), needs=("lat_wan",)),
    # WAN 真的断了只有这里会红：那时没有 RTT 样本，丢包率按上面的规则
    # 直接不算数（单发 ICMP 分不清"断网"和"丢了一个包"）。两个指标分工：
    # 断线是**有没有**，丢包是**好不好**。
    Metric("net", "wan_state", 0, 0, states=(("DOWN", ERR),),
           skip_when=(("status", ("OFFLINE",)),),
           words=("WAN 未拨上", "WAN 断开")),
)

#: 数据源拉取方式（路由器 CGI）。
SOURCE = {"cgi": "/cgi-bin/netpanel.cgi"}
