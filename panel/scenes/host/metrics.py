"""mac 场景的指标注册表（从 core/status.py 搬来，v65 去场景化）。

内核只留 Metric 数据类和分级算法；具体门槛属于场景。
"""
from panel.core.status import Metric, OK, WARN, ERR

METRICS = (
    # --- 本机 ---------------------------------------------------------
    Metric("host", "cpu", 70, 90),
    Metric("host", "mem", 80, 92),
    # 交换的档位压得比内存低：这台机器 16G 内存配 12G 交换，一旦交换
    # 用到 70% 以上，切回前台应用会有肉眼可见的卡。内存 80% 是常态。
    Metric("host", "swp", 70, 88, words=("偏高", "吃紧")),
    Metric("host", "dsk", 85, 93, words=("偏高", "告急")),
    # 温度线比路由器宽：M4 空闲就 45–55°C，跑满能到 95°C 才降频，
    # 而路由器的 temp 是环境温度。75 以上算"偏热"，90 以上才是真该看一眼。
    # 温度的死区单独放大到 12%：见 `Metric.deadband` 的注释——这两个是
    # 唯一会"因为一度之差把整块屏重启一遍"的指标，而它们恰恰最不重要。
    Metric("host", "ct", 75, 90, words=("偏热", "过热"), deadband=0.12),
    Metric("host", "gt", 75, 90, words=("偏热", "过热"), deadband=0.12),
    # GPU 利用率不设"安全线"——跑满正是它该干的事，染成红色只会
    # 让人以为出了故障。这一条登记进来只是为了 `meter()` 能取到判词
    # （正常时返回空串，标签带右端照样显示 `%`）。
    Metric("host", "gm", 101, 102),
)

import os
SOURCE = {"local": [os.path.expanduser("~/.local/bin/macstat")]}
