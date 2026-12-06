"""设备几何：一块面板长什么样，用坐标说清楚。

为什么单独一层
--------------
页面、控件、动作全部建立在"第几行第几列"上。一旦有人把 N4 的 5×4 网格
当成均匀网格写死（比如按 `i // 5, i % 5` 铺 20 个格子），换一台设备就全错，
而且在 Companion 里越界不会报错——键会静默消失。所以坐标规则只能有一份，
放在这里，上层一律通过 `zone.place(i)` 拿坐标，不许自己算。

N4 的真实分区（从 mirabox-stream-dock 1.3.0 的 model 定义里读出来的，不是猜的）
--------------------------------------------------------------------------
row 0-1  col 0-4   10 个按键，每块屏 112×112，事件 push
row 2    col 0-3    4 条 HUD 条屏，176×124，事件 push（模组里叫 Softbutton）
row 2    col 4      滑动条（swipeLeft / swipeRight），没有独立屏内容
row 3    col 0-3    4 个旋钮，事件 push + rotateLeft + rotateRight，没有屏

注意 HUD 条和旋钮**不是**同一排：条屏在 row 2，旋钮在 row 3。设计稿里
"一屏一旋钮"的对应关系是「同列上下」，即 hud(0) 属于 knob(0)。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class Zone:
    """面板上的一个矩形区域，用行/列范围和单格尺寸描述。"""

    name: str
    row0: int
    rows: int
    col0: int
    cols: int
    width: int = 0   # 单格像素宽，0 表示该区域没有独立显示
    height: int = 0

    @property
    def count(self) -> int:
        return self.rows * self.cols

    def place(self, index: int) -> Tuple[int, int]:
        """把序号换成 (row, col)。序号按「先行后列」排，越界立刻抛错。

        Companion 对待越界坐标的做法是静默丢弃，不报错、不警告，按下发现
        没反应。所以这里必须自己检查——这是整个框架里最值得抛异常的地方。
        """
        if not 0 <= index < self.count:
            raise IndexError(
                f"{self.name} 只有 {self.count} 格（{self.rows}×{self.cols}），"
                f"要第 {index} 格，越界。"
            )
        return self.row0 + index // self.cols, self.col0 + index % self.cols

@dataclass(frozen=True)
class Device:
    """一台面板设备 = 若干区域 + 画布总尺寸。"""

    id: str
    name: str
    columns: int
    rows: int
    keys: Zone
    huds: Zone
    knobs: Zone

    def zone(self, name: str) -> Zone:
        try:
            return {"key": self.keys, "hud": self.huds, "knob": self.knobs}[name]
        except KeyError:
            raise KeyError(f"未知区域 {name!r}，只有 key / hud / knob") from None

    def zone_at(self, row: int, col: int):
        """(row, col) 落在哪个区域。不在任何区域里返回 None。

        校验要用它换算"这个控件的图层宽 40% 到底是多少像素"——
        键是 112 宽、条屏是 176 宽，同一个 40% 差 25px，够决定一行字放不放得下。
        """
        for z in (self.keys, self.huds, self.knobs):
            if (z.row0 <= row < z.row0 + z.rows
                    and z.col0 <= col < z.col0 + z.cols):
                return z
        return None

#: MiraBox StreamDock N4 —— 当前唯一在用的实体设备。
N4 = Device(
    id="n4",
    name="StreamDock N4",
    columns=5,
    rows=4,
    keys=Zone("key", row0=0, rows=2, col0=0, cols=5, width=112, height=112),
    huds=Zone("hud", row0=2, rows=1, col0=0, cols=4, width=176, height=124),
    knobs=Zone("knob", row0=3, rows=1, col0=0, cols=4),
)

#: Companion 内置模拟器，8×4，开发时不插硬件也能看效果。
#: 形状和 N4 不同（多 3 列），所以它只能验证"逻辑对不对"，
#: 不能验证"排得好不好看"——排版永远以 N4 为准。
EMULATOR = Device(
    id="emulator",
    name="Companion 内置模拟器",
    columns=8,
    rows=4,
    keys=Zone("key", row0=0, rows=2, col0=0, cols=8, width=112, height=112),
    huds=Zone("hud", row0=2, rows=1, col0=0, cols=4, width=176, height=124),
    knobs=Zone("knob", row0=3, rows=1, col0=0, cols=4),
)

DEVICES = {d.id: d for d in (N4, EMULATOR)}
DEFAULT_DEVICE = N4


def device(id_or_obj=None) -> Device:
    if isinstance(id_or_obj, Device):
        return id_or_obj
    if id_or_obj is None:
        return DEFAULT_DEVICE
    if id_or_obj not in DEVICES:
        raise KeyError(f"未知设备 {id_or_obj!r}，有：{', '.join(DEVICES)}")
    return DEVICES[id_or_obj]
