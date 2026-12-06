"""页号簿：整个面板里唯一知道"第几页是什么"的地方。

为什么页号必须集中管
--------------------
Companion 的页面是绝对页号，跳页靠数字。数字一旦散落在各个场景里，
加一个场景就会把后面所有页号顶掉，而且是**静默错位**：按下去跳到别的
场景，看起来像逻辑 bug，其实是编号漂了。

所以规则只有一条，写在这里：

    page(场景 i) = base + i          每个场景**一页**
    home         = base + 场景数

为什么从"每场景固定 9 页"改成"连续排"（v15，2026-11-09）
----------------------------------------------------------
旧规则是 `1 + i * 9 + sub`，好处是页号变成算术、场景之间互不影响；
代价是每个场景浪费几页——NET 4 个内容页占 9 页、HA 6 个占 9 页，
37 页里 13 个空槽从来没人到过，但每 apply 一次就要为它们生成占位页、
每改一次页面清单就要担心"哪个空槽被落进来了"。

场景砍到一页之后，这个前提没了：4 个场景 + HOME = 5 页，全是实页。
固定步长省下的"算术"只值一次减法，而它带来的占位页、空槽、E1/E10 两条
校验规则全部可以删掉。**连续排让"页号有缺口"在结构上不可能发生。**

代价：加一个场景会把后面所有页号顶掉。这条代价现在是安全的，因为
`detect_base()` 会在每次 apply 前重新算一遍 base，页号不会跨版本被记住。
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Sequence


#: Framework page ids. These are protocol constants (control id namespace and
#: variable prefixes depend on them), not scene knowledge: scenes are plugins,
#: these two pages are part of the kernel. Defined once here.
HOME_ID = "home"
SETTINGS_ID = "settings"


class PageBook:
    """Scene list -> page numbers. Immutable after construction (no mid-flight drift)."""

    def __init__(self, scene_ids: Sequence[str], *, base: int = 1) -> None:
        """`base` is the first page number of this panel.

        Default 1 (panel owns the whole page space). If other pages already
        exist on the machine, set base = existing_count + 1 so both coexist —
        Companion page numbers are global, no grouping, only offset separation.
        """
        if not scene_ids:
            raise ValueError("need at least one scene")
        if len(set(scene_ids)) != len(scene_ids):
            raise ValueError(f"duplicate scene id: {scene_ids}")
        if base < 1:
            raise ValueError(f"base must be >=1, got {base}")
        self._ids: List[str] = list(scene_ids)
        self._index: Dict[str, int] = {sid: i for i, sid in enumerate(self._ids)}
        self._base = base

    # --- basic queries ------------------------------------------------

    @property
    def scenes(self) -> List[str]:
        return list(self._ids)

    @property
    def count(self) -> int:
        return len(self._ids)

    def index(self, scene_id: str) -> int:
        try:
            return self._index[scene_id]
        except KeyError:
            raise KeyError(f"unregistered scene {scene_id!r}, have: {', '.join(self._ids)}") from None

    def page(self, scene_id: str, sub: int = 0) -> int:
        """Scene -> page number. `sub` only accepts 0.

        Kept because call sites are many (`book.page("net", 0)`) and it is
        self-documenting. Non-zero raises: silently ignoring sub would make
        `page("net", 3)` return NET's page, swallowing a call that should fail.
        """
        if sub != 0:
            raise ValueError(
                f"scene {scene_id} has one page, sub must be 0, got {sub!r}"
            )
        return self._base + self.index(scene_id)

    # --- navigation helpers -------------------------------------------

    def next_scene(self, scene_id: str) -> str:
        return self._ids[(self.index(scene_id) + 1) % self.count]

    def prev_scene(self, scene_id: str) -> str:
        return self._ids[(self.index(scene_id) - 1) % self.count]

    @property
    def home_page(self) -> int:
        """HOME page. After all scenes, always present, always one page.

        Why not page 1: base may follow other panels. HOME after scenes is a
        constant offset; putting it first would shift every scene by one —
        exactly where page-drift bugs love to live.
        """
        return self._base + self.count

    @property
    def settings_page(self) -> int:
        """SETTINGS page: one after HOME. HOME K4 press enters here (v68).

        Why a page instead of direct toggle: settings is "go in and pick one";
        language/theme/future options live in cells here. Direct toggle = mispress.
        """
        return self.home_page + 1

    @property
    def base(self) -> int:
        return self._base

    @property
    def total_pages(self) -> int:
        return self.count + 2

    @property
    def page_range(self) -> range:
        """Page range this panel owns. Deploy uses it to detect collisions."""
        return range(self._base, self._base + self.total_pages)

    def describe(self) -> str:
        lines = []
        for i, sid in enumerate(self._ids):
            p = self._base + i
            lines.append("  %d. %-8s page %2d" % (i, sid, p))
        lines.append("     HOME     page %2d (boot)" % self.home_page)
        lines.append("     SETTINGS page %2d" % self.settings_page)
        return "\n".join(lines)

