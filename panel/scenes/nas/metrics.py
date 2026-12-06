"""nas 场景的指标注册表（从 core/status.py 搬来，v65 去场景化）。

内核只留 Metric 数据类和分级算法；具体门槛属于场景。
"""
from panel.core.status import Metric, OK, WARN, ERR

METRICS = (
    # --- 存储（群晖 NAS）----------------------------------------------
    # 磁盘只涨不跌，和 mac.dsk 同一个理由定 85/93：67% 是常态，拿 CPU 那把
    # 尺子量它，结果是天天报警然后所有人学会无视。
    Metric("nas", "sp", 85, 93, words=("偏满", "告急")),
    # 阵列和缓存都是"缺几个成员"。1 个缺失 = 降级（RAID5 还能跑、但再坏一块
    # 就没了），2 个 = 数据没了。这两条不是"百分之多少"的量，别合并成一条。
    Metric("nas", "pool_bad", 1, 2, words=("降级", "失效")),
    Metric("nas", "cache_bad", 1, 2, words=("降级", "失效")),
    # 硬盘温度是另一把尺子：紫盘待机 33°C、满载 42°C，55°C 以上该查风道。
    # 用 CPU 的 75/90 会永远绿着——那等于没有这一格。
    Metric("nas", "dsk", 45, 55, words=("偏热", "过热")),
    # 校验：DSM 自己的建议周期是每月一次。45 天算"该跑了"，100 天算"拖太久"。
    # 之所以不设成 30/60，是因为一个每天都在闪黄的格子会被无视——而这格
    # 要的正是"它终于黄了，去按 K2"。
    # 唯一一条 `home=False`：它回答"该做维护了"，不回答"出事了"。
    Metric("nas", "scrub_d", 45, 100, words=("偏久", "太久"), home=False),
    Metric("nas", "cpu", 70, 90),
    Metric("nas", "mem", 80, 92),
    # 容器退出：1 个就是"某个服务挂了"，3 个以上基本等于 Docker 起不来。
    Metric("nas", "cont_bad", 1, 3, words=("有退出", "多挂")),
    # 备份：Time Machine 正常一小时一次。30 小时没动静说明链路断了（Mac 那
    # 头看不出来，它只会一直重试），72 小时以上基本可以确认已停。
    Metric("nas", "bak_h", 30, 72, words=("偏旧", "太久")),
)

import os
SOURCE = {"local": [os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "scripts", "nasstat")]}
