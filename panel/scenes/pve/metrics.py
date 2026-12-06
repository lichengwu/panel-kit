"""pve 场景的指标注册表（从 core/status.py 搬来，v65 去场景化）。

内核只留 Metric 数据类和分级算法；具体门槛属于场景。
"""
from panel.core.status import Metric, OK, WARN, ERR

METRICS = (
    # --- 虚拟化 -------------------------------------------------------
    Metric("pve", "cpu", 70, 90),
    Metric("pve", "mem", 80, 92),
    Metric("pve", "disk_worst", 80, 90, words=("偏满", "告急")),
)

#: 数据源拉取方式（路由器 CGI）。
SOURCE = {"cgi": "/cgi-bin/pvepanel.cgi"}
