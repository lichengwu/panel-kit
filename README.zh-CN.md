<div align="center">

# ⌗ panel-kit

**把 LCD 宏面板当代码写。**
场景 · 排版 · 主题 · 交互 —— 全用 Python。构建、校验、部署，不点 GUI。

[![tests](https://github.com/lichengwu/panel-kit/actions/workflows/tests.yml/badge.svg)](https://github.com/lichengwu/panel-kit/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)](https://www.python.org)
[![dependencies: zero](https://img.shields.io/badge/dependencies-0-brightgreen)](#)
[![tests: 320+](https://img.shields.io/badge/tests-320%2B%20offline-success)](#)
[![i18n: zh·en](https://img.shields.io/badge/i18n-zh%C2%B7en-orange)](#)
[![Agent friendly](https://img.shields.io/badge/Agent-friendly-8A2BE2)](AGENTS.md)

[English](README.md) · [中文](README.zh-CN.md) · [Agent 指南](AGENTS.md) · [排查手册](docs/TROUBLESHOOTING.md) · [安全](docs/SECURITY.md) · [选题库](IDEAS.md)

</div>

---

<table>
  <tr>
    <td><a href="docs/gallery/home.png"><img src="docs/gallery/thumb-home.png" width="200"><br><sub>HOME</sub></a></td>
    <td><a href="docs/gallery/net.png"><img src="docs/gallery/thumb-net.png" width="200"><br><sub>NET</sub></a></td>
    <td><a href="docs/gallery/pve.png"><img src="docs/gallery/thumb-pve.png" width="200"><br><sub>PVE</sub></a></td>
    <td><a href="docs/gallery/ha.png"><img src="docs/gallery/thumb-ha.png" width="200"><br><sub>HA</sub></a></td>
  </tr>
  <tr>
    <td><a href="docs/gallery/host.png"><img src="docs/gallery/thumb-host.png" width="200"><br><sub>HOST</sub></a></td>
    <td><a href="docs/gallery/nas.png"><img src="docs/gallery/thumb-nas.png" width="200"><br><sub>NAS</sub></a></td>
    <td><a href="docs/gallery/bambu.png"><img src="docs/gallery/thumb-bambu.png" width="200"><br><sub>BAMBU</sub></a></td>
    <td><a href="docs/gallery/settings.png"><img src="docs/gallery/thumb-settings.png" width="200"><br><sub>SETTINGS</sub></a></td>
  </tr>
</table>

<sub>demo 数据渲染，不用硬件就能看到。点缩略图看整页大图。</sub>

## 开箱即用的 6 个场景

网络 / PVE / Home Assistant / Mac / NAS / 拓竹打印机。
9 套主题、运行期染色（告警变色不重启）、17 条校验规则、320+ 条离线测试。

## 零配置上手

```bash
python3 -m unittest discover -s tests   # 全离线，不连网、不接硬件
python3 -m panel build                  # 校验
python3 -m panel preview                # 渲染 HTML，浏览器打开
```

不需要硬件。上真机：

```bash
cp site.example.json ~/.panel-kit/site.json   # 填你的主机
python3 -m panel diff                         # 预演
python3 -m panel apply --yes                  # 写库
```

`apply` 只创建页、控件和变量，**不创建给它们喂数据的触发器**——新机器上
格子会一直是空的，直到采集器装好：

```bash
python3 companion/scripts/enable-rest-api.py   # 打开 REST API（运行期染色要用）
python3 companion/scripts/add-net-poller.py    # 每个数据源一个脚本，只装你配置了的
python3 companion/scripts/add-ha-poller.py     # （每个脚本会先停 Companion）
python3 tools/companion-check.py --restart
python3 tools/panel-triggers.py apply          # 间隔、路径、启停
python3 -m panel doctor                        # 全绿？
```

依赖路由器的场景（NET / PVE / HA）还要部署 CGI（`router/deploy.sh`）；
HOST 需要 `~/.local/bin/macstat`（软链到 `scripts/macstat`）。

## 安全

面板脚本使用 Companion 的旧版 HTTP API，它**没有鉴权、且监听所有网卡**。
在可信的家庭网络里没问题；其他环境请封掉 8000 端口的入站。详情、实测的
暴露面和缓解办法见 [docs/SECURITY.md](docs/SECURITY.md)。端口开放时，`panel doctor` 会告警。

## 交互设计

四颗旋钮一套心智模型：**K1** 作用于当前页、**K2** 刷新本场景、**K3** 在本层内选、
**K4** 永远向上一层——落点总是一个总览，不做相对跳页。场景页十格全给内容，
回 HOME 统一靠 K4 按下；危险动作（打印机暂停）需 60 秒内二次确认。

完整契约——键位分工、条屏措辞、反馈时序、以及每条选择背后的理由——见
[docs/交互契约-v9.md](docs/交互契约-v9.md)。

## 设计资产

- `docs/交互契约-v9.md`：K1–K4 分工、两道确认、离线不伪装
- `docs/框架-面板即代码.md`：3400 行决策史，每个坑有"为什么"
- `IDEAS.md`：想看到别人做什么（二次开发选题库）

## 文档导航

**状态：0.1.0** —— 现在可用；1.0 之前面板 schema 与 CLI 可能在小版本间变化。入口：

- [docs/README.md](docs/README.md) —— 全部设计与评审文档索引
- [docs/SECURITY.md](docs/SECURITY.md) —— 威胁模型与网络边界
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) —— 症状→原因→一条命令定位
- [docs/交互契约-v9.md](docs/交互契约-v9.md) —— 交互契约
- [docs/框架-面板即代码.md](docs/框架-面板即代码.md) —— 框架深度解析
- [CHANGELOG.md](CHANGELOG.md) · [IDEAS.md](IDEAS.md)（路线图）· [SUPPORT.md](SUPPORT.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)

## 许可

MIT
