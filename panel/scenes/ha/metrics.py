"""ha 场景的指标注册表（从 core/status.py 搬来，v65 去场景化）。

内核只留 Metric 数据类和分级算法；具体门槛属于场景。
"""
from panel.core.status import Metric, OK, WARN, ERR

METRICS = (
    # --- 家居 ---------------------------------------------------------
    # 开着的门窗不是"故障"，是"要去看一眼"。所以 err 那条永远到不了
    # （999 处门窗），等于只有 warn 一档。
    Metric("ha", "doors_open", 1, 999, words=("有开", "有开")),
    # PM2.5 的 4 档判词（优/良/轻度/中度）在 levels.py 里，这里只管染色，
    # 所以门槛直接取 AQI 的 35 / 115 两条线。
    Metric("ha", "pm25", 36, 116, words=("轻度", "中度")),
)

#: 数据源拉取方式（路由器 CGI）。
SOURCE = {"cgi": "/cgi-bin/hapanel.cgi"}
