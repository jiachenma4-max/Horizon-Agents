"""網路預檢：啟動時、每 10 分鐘、偵測到網路變化時執行。任何一項不通過，對應的雲端服務就不會被調用，
整個系統自動退回純本地模式（本地模型和四級記憶不受影響）。

檢查項：DNS 解析 → TCP 443 → TLS 憑證驗證 → 服務商狀態頁 → 地區策略 → API 授權（不消耗 token 的模型列表接口）。

地區策略以「使用者申報的實際所在地區」為準：沒申報、或申報地區不在服務商支援範圍內，雲端一律停用。
網路出口地區（可選檢查）只能用來進一步停用，不能用來啟用——它查到的是 IP 所在地，不代表人的實際位置。"""
import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request

# 已知不支援的地區（ISO 3166-1 alpha-2）。以服務商官方「支援的國家和地區」頁面為準，可在 config.json 裏修改。
DEFAULT_UNSUPPORTED = ["CN", "HK", "MO", "RU", "BY", "IR", "KP", "SY", "CU"]


def check_host(host, port=443, timeout=8):
    """有系統代理時經代理做一次 HTTPS 請求（和 SDK / Codex 走同一條路），否則直連檢查 DNS → TCP → TLS。"""
    proxies = urllib.request.getproxies()
    if proxies.get("https") or proxies.get("http"):
        r = {"host": host, "dns": True, "tcp": False, "tls": False, "ms": None, "error": "", "via": "proxy"}
        t0 = time.time()
        try:
            req = urllib.request.Request(f"https://{host}/", method="HEAD", headers={"User-Agent": "HorizonAgents-preflight"})
            try:
                urllib.request.urlopen(req, timeout=timeout).close()
            except urllib.error.HTTPError:
                pass  # 有 HTTP 狀態碼就說明 TLS 握手成功、服務可達
            r.update(tcp=True, tls=True, ms=int((time.time() - t0) * 1000))
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            r["error"] = f"TLS 憑證驗證失敗：{reason}" if isinstance(reason, ssl.SSLError) else f"經代理連線失敗：{reason}"
        except OSError as e:
            r["error"] = f"經代理連線失敗：{e}"
        return r
    r = {"host": host, "dns": False, "tcp": False, "tls": False, "ms": None, "error": "", "via": "direct"}
    t0 = time.time()
    try:
        socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        r["dns"] = True
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=timeout) as s:
            r["tcp"] = True
            with ctx.wrap_socket(s, server_hostname=host) as ts:
                r["tls"] = bool(ts.getpeercert())
        r["ms"] = int((time.time() - t0) * 1000)
    except socket.gaierror as e:
        r["error"] = f"DNS 解析失敗：{e}"
    except ssl.SSLError as e:
        r["error"] = f"TLS 憑證驗證失敗：{e.reason or e}"
    except OSError as e:
        r["error"] = f"連線失敗：{e}"
    return r


def status_page(url, timeout=6):
    """Statuspage 標準接口：indicator = none / minor / major / critical。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "HorizonAgents-preflight"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        st = d.get("status") or {}
        return {"indicator": st.get("indicator", "unknown"), "description": st.get("description", "")}
    except Exception as e:  # noqa: BLE001
        return {"indicator": "unknown", "description": f"狀態頁不可用：{type(e).__name__}"}


def egress_region(timeout=6):
    """網路出口所在地區（Cloudflare trace）。只取 loc，不保存完整 IP。"""
    try:
        req = urllib.request.Request("https://www.cloudflare.com/cdn-cgi/trace", headers={"User-Agent": "HorizonAgents-preflight"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            kv = dict(line.split("=", 1) for line in resp.read().decode("utf-8").splitlines() if "=" in line)
        ip = kv.get("ip", "")
        return {"loc": kv.get("loc"), "ip_tag": (str(abs(hash(ip)) % 10 ** 6) if ip else None)}
    except Exception as e:  # noqa: BLE001
        return {"loc": None, "ip_tag": None, "error": type(e).__name__}


def local_ip():
    """本機出口網卡 IP（UDP connect 不發包），用來偵測網路切換。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return None


def region_verdict(sec, provider, egress_loc):
    declared = (sec.get("declared_region") or "").strip().upper()
    unsupported = [x.upper() for x in (sec.get("unsupported_regions", {}).get(provider) or DEFAULT_UNSUPPORTED)]
    if not declared:
        return False, "尚未申報實際所在地區（設定 → 雲端協作）"
    if declared in unsupported:
        return False, f"你申報的所在地區 {declared} 不在該服務商支援範圍內，雲端停用、僅用本地模型"
    if sec.get("check_egress_region", True) and egress_loc:
        if egress_loc.upper() in unsupported:
            return False, f"網路出口地區 {egress_loc} 不在支援範圍內，暫停雲端調用"
        if sec.get("egress_must_match", True) and egress_loc.upper() != declared:
            return False, f"網路出口地區 {egress_loc} 與申報地區 {declared} 不一致，為安全起見暫停雲端調用"
    return True, ""


class Preflight:
    def __init__(self, manager, cfg):
        self.manager = manager
        self.cfg = cfg
        self.report = {"at": None, "running": False, "mode": "local", "network": {}, "providers": {}}
        self._lock = threading.Lock()
        self._last_ip = None

    def run(self):
        if not self._lock.acquire(blocking=False):
            return self.report
        try:
            self.report["running"] = True
            sec = self.cfg.get("security", {})
            net = {"local_ip_changed": False}
            ip = local_ip()
            net["online"] = ip is not None
            net["egress"] = egress_region() if sec.get("check_egress_region", True) and ip else {"loc": None}
            providers = {}
            for name, prov in self.manager.providers.items():
                p = {"enabled": prov.enabled(), "checks": []}
                if not p["enabled"]:
                    p.update(ready=False, reason="未啟用")
                    providers[name] = p
                    continue
                host = check_host(prov.host)
                p["host"] = host
                st = status_page(prov.status_url) if prov.status_url else {"indicator": "unknown"}
                p["status"] = st
                ok_reg, why_reg = region_verdict(sec, name, net["egress"].get("loc"))
                p["region_ok"] = ok_reg
                reason = ""
                if not host["dns"] or not host["tls"]:
                    reason = host["error"] or "網路不通"
                elif not ok_reg:
                    reason = why_reg
                elif st.get("indicator") in ("major", "critical"):
                    reason = f"服務商狀態異常：{st.get('description')}"
                else:
                    avail, why = prov.available()
                    if not avail:
                        reason = why
                    else:
                        try:
                            info = prov.auth_check()
                            p["auth"] = "ok"
                            p["models"] = info.get("models", [])[:60]
                            p["login"] = info.get("login")
                            self.manager.breakers[name].record("ok", 200)
                        except Exception as e:  # noqa: BLE001
                            kind, status, ra = self.manager.classify(name, e)
                            self.manager.breakers[name].record(kind, status, ra)
                            p["auth"] = kind
                            reason = f"授權檢查失敗（{status or kind}）：{str(e)[:160]}"
                ok_b, why_b = self.manager.breakers[name].allow()
                if not reason and not ok_b:
                    reason = why_b
                p.update(ready=not reason, reason=reason)
                providers[name] = p
            self.manager.breakers.save()
            self._last_ip = ip
            self.report = {"at": time.time(), "running": False, "network": net, "providers": providers,
                           "mode": "hybrid" if any(v.get("ready") for v in providers.values()) else "local"}
            return self.report
        finally:
            self.report["running"] = False
            self._lock.release()

    def loop(self):
        """背景：每 30 秒看一眼本機 IP，有變化或滿 10 分鐘就重新預檢。"""
        last = 0
        while True:
            time.sleep(30)
            ip = local_ip()
            interval = float(self.cfg.get("security", {}).get("preflight_minutes", 10)) * 60
            if ip != self._last_ip or time.time() - last > interval:
                try:
                    self.run()
                except Exception as e:  # noqa: BLE001
                    print("預檢失敗：", e)
                last = time.time()
