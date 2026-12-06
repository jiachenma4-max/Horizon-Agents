"""溫度感測元件（LibreHardwareMonitor）下載的離線測試：假的 Release 資訊 + 本機假伺服器，不連網。

    python -m unittest tests.test_sensors -v
"""
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="horizon-sensors-test-"))
os.environ.setdefault("HORIZON_DATA", str(TMP / "data"))
sys.path.insert(0, str(ROOT))

from harness import firstrun as F  # noqa: E402
from harness import thermal as T  # noqa: E402


def make_zip(nested=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        prefix = "LibreHardwareMonitor/" if nested else ""
        z.writestr(prefix + "LibreHardwareMonitorLib.dll", b"MZ fake dll")
        z.writestr(prefix + "HidSharp.dll", b"MZ fake")
    return buf.getvalue()


class _H(BaseHTTPRequestHandler):
    body = b""

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)


class FetchLhm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/LibreHardwareMonitor.zip"
        cls.orig = (F._get, F.LHM_DEST, F.C.ROOT, T.find_lhm)

    @classmethod
    def tearDownClass(cls):
        F._get, F.LHM_DEST, F.C.ROOT, T.find_lhm = cls.orig
        cls.srv.shutdown()

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=TMP))
        F.C.ROOT = self.root
        F.LHM_DEST = self.root / "runtime" / "LibreHardwareMonitor-0.9.6"
        T.find_lhm = lambda: None
        self.orig_get = self.orig[0]

    def release(self, data, digest=None):
        rel = {"assets": [{"name": F.LHM_ASSET, "browser_download_url": self.url,
                           "digest": digest if digest is not None else "sha256:" + hashlib.sha256(data).hexdigest()}]}
        _H.body = data
        real_get = self.orig_get

        def fake_get(url, timeout=30):
            if "api.github.com" in url:
                return io.BytesIO(json.dumps(rel).encode())
            return real_get(url, timeout)
        F._get = fake_get

    def test_download_verify_extract(self):
        for nested in (False, True):  # 壓縮檔可能多包一層資料夾
            self.setUp()
            self.release(make_zip(nested))
            d = Path(F.fetch_lhm(progress=lambda *a: None))
            self.assertTrue((d / "LibreHardwareMonitorLib.dll").exists())
            self.assertIn("Mozilla Public License 2.0", (d / "SOURCE.txt").read_text(encoding="utf-8"))
            self.assertFalse((self.root / "runtime" / "_download").exists())

    def test_bad_digest_installs_nothing(self):
        self.release(make_zip(), digest="sha256:" + "0" * 64)
        with self.assertRaises(RuntimeError):
            F.fetch_lhm(progress=lambda *a: None)
        self.assertFalse(F.LHM_DEST.exists())

    def test_missing_digest_refused(self):
        self.release(make_zip(), digest="")
        with self.assertRaises(RuntimeError):
            F.fetch_lhm(progress=lambda *a: None)
        self.assertFalse(F.LHM_DEST.exists())


class FindLhm(unittest.TestCase):
    def test_finds_runtime_copy(self):
        root = Path(tempfile.mkdtemp(dir=TMP)) / "Horizon"
        d = root / "runtime" / "LibreHardwareMonitor-0.9.6"
        d.mkdir(parents=True)
        (d / "LibreHardwareMonitorLib.dll").write_bytes(b"MZ")
        from harness import config as C
        old = C.ROOT
        C.ROOT = root
        try:
            self.assertEqual(Path(T.find_lhm()), d)  # find_lhm 每次調用時才讀 config.ROOT
        finally:
            C.ROOT = old


if __name__ == "__main__":
    unittest.main()
