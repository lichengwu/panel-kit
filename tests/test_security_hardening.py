"""安全加固门禁（2026-12 深度 review 落地）。

每条对应一个真实发现，守的是"修复不许被悄悄改回去"：
  H1  路由器 CGI 无鉴权 + ACAO:*  → 任意网页可跨域读家庭状态 / 触发写端点
  M1  DSM 密码进 URL + 明文 shell → 嗅探 / root 注入
  M2  HA/PVE/Clash 令牌进 curl argv → 路由器上任何本地进程 `ps` 可见
  M3  n4-virtual /input 无类型/Host 校验 → 浏览器免预检按键 + DNS rebinding
  M4  bambu CERT_NONE / PVE -k    → MITM 可偷打印机 access code / PVE 令牌
  L3  superuser.json 全通配 ACL   → 最小授权
  L4  备份继承源库权限            → 库里有明文凭据，备份必须 600

结构断言读源码（路由器不在 CI 里，ucode 没法跑）；功能断言只跑纯逻辑，
零外部依赖、不碰真机——和全仓测试同一个契约。
"""
from __future__ import annotations

import glob
import importlib
import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


class TestRouterCGIHardening(unittest.TestCase):
    def test_no_cors_wildcard_on_any_cgi(self):
        """ACAO:* 让任意网站跨域读 LAN 数据（门窗/有人/MAC/节点名单）。
        面板侧消费者（Companion generic-http、触发器）都是服务端请求，
        不需要 CORS；n4-virtual 网页走自己的同源 /state。"""
        hits = []
        for p in glob.glob(os.path.join(ROOT, "router", "*.cgi")):
            with open(p, encoding="utf-8") as f:
                if "Access-Control-Allow-Origin" in f.read():
                    hits.append(os.path.relpath(p, ROOT))
        self.assertEqual(hits, [], "CGI 不许带 CORS 通配")

    def test_write_endpoints_require_shared_key(self):
        """clashset / haact 是写端点：必须校验 PANEL_WRITE_KEY，
        未配置时 fail-closed（拒绝），不是放行。"""
        for name in ("clashset.uc", "haact.uc"):
            src = _read(os.path.join("router", name))
            self.assertIn("PANEL_WRITE_KEY", src, name)
            self.assertIn("qparam('k')", src, name)

    def test_no_bearer_token_in_argv(self):
        """令牌经 curl -K 配置文件（mktemp 600）传，不进命令行：
        `ps` 对路由器上所有本地进程可见 argv。"""
        for p in glob.glob(os.path.join(ROOT, "router", "*.uc")):
            with open(p, encoding="utf-8") as f:
                src = f.read()
            if "Authorization" not in src:
                continue
            self.assertNotIn("Bearer %s", src, os.path.basename(p))
            self.assertIn("-K", src, os.path.basename(p))

    def test_dsm_password_not_in_url(self):
        """DSM 登录走 POST + --data-urlencode（经 -K 文件），
        密码不进 URL query（明文 HTTP + 对端日志 + argv 三处泄露）。"""
        src = _read("router/naspanel.uc")
        self.assertNotIn("passwd=%s", src)
        self.assertIn("data-urlencode", src)
        self.assertIn('request = "POST"', src)

    def test_dsm_dead_sid_cache_removed(self):
        self.assertNotIn("DJ_CACHE", _read("router/naspanel.uc"))

    def test_superuser_acl_is_read_only(self):
        """面板链路只读 ubus（getHostHints / wan status）。
        全通配写授权没有任何消费者，只扩大攻击面。"""
        acl = json.loads(_read("router/superuser.json"))
        self.assertNotIn("write", acl["superuser"])
        self.assertIn("read", acl["superuser"])

    def test_netstat_validates_ping_hosts(self):
        """conf 值进 popen 前先验形状：域名/IP 字符集之外一律不探。"""
        src = _read("router/netstat.uc")
        self.assertRegex(src, r"match\(host, /\^\[A-Za-z0-9")

    def test_pve_supports_cert_pinning(self):
        src = _read("router/pvepanel.uc")
        self.assertIn("PVE_PIN", src)
        self.assertIn("pinnedpubkey", src)

    def test_fnos_ssh_target_validated(self):
        src = _read("router/naspanel.uc")
        self.assertRegex(src, r"match\([^\n]*FNOS|FNOS[^\n]*match\(")

    def test_clash_secret_resolution(self):
        """secret 不硬编码、不绑死单一文件名：panel-kit.conf CLASH_SECRET
        显式覆盖 → 运行中进程的 -f 配置（OpenClash 安装各异：config.yaml /
        lite.yaml）→ 常规 config.yaml。"""
        for name in ("clashpanel.uc", "clashset.uc"):
            src = _read(os.path.join("router", name))
            self.assertIn("CLASH_SECRET", src, name)
            self.assertIn("/proc/", src, name)

    def test_confval_uses_prefix_match_not_string_regex(self):
        """路由器 ucode 实测：match() 的字符串模式不编译为正则（NO MATCH），
        且无 regex() 构造器。confVal 必须用前缀字符串匹配，否则环境绑定
        全部读空（2026-12-05 旁路由真机验证抓出）。"""
        for p in glob.glob(os.path.join(ROOT, "router", "*.uc")):
            with open(p, encoding="utf-8") as f:
                src = f.read()
            if "function confVal" in src:
                self.assertNotIn("match(line, '^' + key", src, os.path.basename(p))
                self.assertIn("index(line, prefix)", src, os.path.basename(p))


class TestVirtualSurfaceHardening(unittest.TestCase):
    def test_input_requires_json_content_type(self):
        """application/json 强制跨域预检（服务端不应答 OPTIONS）→
        恶意网页的 text/plain '简单请求' 按不了键。"""
        src = _read("surfaces/n4-virtual/main.js")
        self.assertIn("application/json", src)
        self.assertIn("415", src)

    def test_host_header_checked(self):
        """DNS rebinding 防线：Host 不是 loopback 一律 403
        （N4V_HOST=0.0.0.0 是显式 LAN opt-in，除外）。"""
        src = _read("surfaces/n4-virtual/main.js")
        self.assertIn("headers.host", src)
        self.assertIn("403", src)


class TestBackupPermissions(unittest.TestCase):
    def test_backup_is_owner_only(self):
        """db.sqlite 的 instances 表有明文 HA token 和连接口令；
        备份不许继承源库的 world-readable 权限。"""
        deploy_db = importlib.import_module("panel.deploy.db")
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "db.sqlite")
            with open(src, "w") as f:
                f.write("not a real db")
            os.chmod(src, 0o644)
            bak = deploy_db.backup(src)
            mode = stat.S_IMODE(os.stat(bak).st_mode)
            self.assertEqual(mode, 0o600, oct(mode))


def _load_bambu() -> Any:
    path = os.path.join(ROOT, "scripts", "bambu")
    loader = SourceFileLoader("bambu_cli_sec", path)
    spec = importlib.util.spec_from_loader("bambu_cli_sec", loader)
    assert spec is not None
    mod: Any = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class TestBambuCertPinning(unittest.TestCase):
    def setUp(self):
        self.mod = _load_bambu()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.mod.PIN_DIR = self._tmp.name

    def test_first_connect_pins_and_is_owner_only(self):
        self.assertTrue(self.mod._pin_check("p1s", b"DER-A"))
        p = os.path.join(self._tmp.name, "bambu-p1s.pin")
        self.assertTrue(os.path.exists(p))
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)

    def test_same_cert_accepted(self):
        self.assertTrue(self.mod._pin_check("p1s", b"DER-A"))
        self.assertTrue(self.mod._pin_check("p1s", b"DER-A"))

    def test_different_cert_rejected(self):
        """MITM 换了证书 → 指纹不符 → 拒连（access code 不发出去）。"""
        self.assertTrue(self.mod._pin_check("p1s", b"DER-A"))
        self.assertFalse(self.mod._pin_check("p1s", b"DER-EVIL"))

    def test_printers_pinned_independently(self):
        self.assertTrue(self.mod._pin_check("p1s", b"DER-A"))
        self.assertTrue(self.mod._pin_check("p2s", b"DER-B"))
        self.assertFalse(self.mod._pin_check("p2s", b"DER-A"))


def _load_screenoff() -> Any:
    path = os.path.join(ROOT, "scripts", "screenoff.py")
    spec = importlib.util.spec_from_file_location("screenoff_sec", path)
    assert spec is not None and spec.loader is not None
    mod: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestScreenoffWriteKey(unittest.TestCase):
    def setUp(self):
        self.mod = _load_screenoff()
        self.mod.ROUTER = "http://10.0.0.1/cgi-bin/haact.cgi?act=screenoff"

    def test_key_appended_from_site(self):
        self.mod.WRITE_KEY = "s3cret"
        self.assertEqual(self.mod._router_url(),
                         "http://10.0.0.1/cgi-bin/haact.cgi?act=screenoff&k=s3cret")

    def test_no_key_configured_url_unchanged(self):
        self.mod.WRITE_KEY = ""
        self.assertEqual(self.mod._router_url(), self.mod.ROUTER)

    def test_key_already_in_url_not_doubled(self):
        self.mod.WRITE_KEY = "s3cret"
        self.mod.ROUTER += "&k=manual"
        self.assertEqual(self.mod._router_url(), self.mod.ROUTER)

    def test_no_router_stays_empty(self):
        self.mod.ROUTER = ""
        self.mod.WRITE_KEY = "s3cret"
        self.assertEqual(self.mod._router_url(), "")


class TestHygieneGateCoverage(unittest.TestCase):
    def test_gate_scans_ci_and_web_files(self):
        """.yml（CI）/ .html（虚拟面板网页）曾经绕过隐私扫描。"""
        src = _read("tests/test_secret_hygiene.py")
        for ext in (".yml", ".yaml", ".html"):
            self.assertIn(f'"{ext}"', src)

    def test_no_owner_username_exception(self):
        """(?!lic) 例外等于放行作者自己的 /Users 路径。"""
        self.assertNotIn("(?!lic)", _read("tests/test_secret_hygiene.py"))


if __name__ == "__main__":
    unittest.main()
