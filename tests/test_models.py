"""模型檔的離線測試：GGUF 檔頭辨認、下載方案、斷點續傳 / 校驗（用本機的假伺服器，不連網）。

    python -m unittest tests.test_models -v
"""
import hashlib
import os
import struct
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="horizon-models-test-"))
os.environ.setdefault("HORIZON_DATA", str(TMP / "data"))
sys.path.insert(0, str(ROOT))

from harness import gguf  # noqa: E402
from harness import models as M  # noqa: E402


def gguf_bytes(kv, pad=0):
    """做一個只有中繼資料的最小 GGUF（v3）。kv: [(鍵, 值)]，值支援 str / int / list[str]。"""
    def s(x):
        b = x.encode("utf-8")
        return struct.pack("<Q", len(b)) + b
    out = b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", 0) + struct.pack("<Q", len(kv))
    for k, v in kv:
        out += s(k)
        if isinstance(v, str):
            out += struct.pack("<I", 8) + s(v)
        elif isinstance(v, list):
            out += struct.pack("<I", 9) + struct.pack("<I", 8) + struct.pack("<Q", len(v)) + b"".join(s(x) for x in v)
        else:
            out += struct.pack("<I", 4) + struct.pack("<I", v)
    return out + b"\0" * pad


QWEN4 = [("general.architecture", "qwen4exp"), ("general.name", "Qwen4-35B-A3B"), ("general.size_label", "256x23B"),
         ("qwen4exp.block_count", 40), ("qwen4exp.expert_count", 256), ("qwen4exp.expert_used_count", 8),
         ("tokenizer.ggml.tokens", ["a", "b", "c"])]


class Header(unittest.TestCase):
    def test_identify_renamed_model(self):
        p = TMP / "renamed-model.gguf"  # 檔名看不出是 Qwen4
        p.write_bytes(gguf_bytes(QWEN4))
        ok, info = gguf.identify(p)
        self.assertTrue(ok)
        self.assertEqual((info["arch"], info["experts"], info["experts_used"], info["layers"]), ("qwen4exp", 256, 8, 40))

    def test_other_models_and_garbage(self):
        p = TMP / "llama.gguf"
        p.write_bytes(gguf_bytes([("general.architecture", "llama"), ("general.name", "Llama-3-8B")]))
        self.assertFalse(gguf.identify(p)[0])
        q = TMP / "junk.gguf"
        q.write_bytes(b"not a gguf at all")
        self.assertIsNone(gguf.identify(q)[0])

    def test_classify_and_siblings(self):
        d = TMP / "sib"
        d.mkdir(exist_ok=True)
        main = d / "whatever-00001-of-00002.gguf"
        main.write_bytes(gguf_bytes(QWEN4))
        (d / "vision.gguf").write_bytes(gguf_bytes([("general.architecture", "clip"), ("general.name", "Qwen4-35B-A3B")]))
        (d / "mtp-Qwen4-35B-A3B-Q4_0.gguf").write_bytes(gguf_bytes(QWEN4[:2] + [("general.size_label", "256x1.1B")]))
        self.assertEqual(M.classify_file(main)[0], "main")
        sib = M.siblings(main)
        self.assertTrue(sib["mmproj"].endswith("vision.gguf"))  # 改過檔名的 mmproj 也靠檔頭找到
        self.assertTrue(sib["mtp"].endswith("mtp-Qwen4-35B-A3B-Q4_0.gguf"))


def fake_files(sizes_gb, sha=True):
    out = []
    for path, gb in sizes_gb:
        out.append({"path": path, "size": int(gb * 2 ** 30), "sha256": hashlib.sha256(path.encode()).hexdigest() if sha else ""})
    return out


GGML_ORG = fake_files([("Qwen4-35B-A3B-Q2_K-00001-of-00002.gguf", 0.01), ("Qwen4-35B-A3B-Q2_K-00002-of-00002.gguf", 26),
                       ("Qwen4-35B-A3B-Q4_K-00001-of-00002.gguf", 0.01), ("Qwen4-35B-A3B-Q4_K-00002-of-00002.gguf", 30.7),
                       ("Qwen4-35B-A3B-Q8_0.gguf", 45.6), ("mmproj-Qwen4-35B-A3B-Q8_0.gguf", 0.6),
                       ("mtp-Qwen4-35B-A3B-Q4_0.gguf", 1.0), ("mtp-Qwen4-35B-A3B-BF16.gguf", 3.5), ("Qwen4-35B-A3B-imatrix.gguf", 0.4)])
# Q4_K_M 和 Q4_K 是同一組檔案（同樣的 SHA256）
GGML_ORG += [dict(f, path=f["path"].replace("Q4_K-", "Q4_K_M-")) for f in GGML_ORG if "Q4_K-" in f["path"]]
BIG = {"ram_gb": 32, "gpus": [{"vendor": "nvidia", "name": "RTX 5080", "vram_gb": 16, "integrated": False}], "cpu": {}}
SMALL = {"ram_gb": 25, "gpus": [{"vendor": "nvidia", "name": "RTX 3060", "vram_gb": 8, "integrated": False}], "cpu": {}}


class Plan(unittest.TestCase):
    def test_recommends_q4k_with_mmproj(self):
        p = M.plan(GGML_ORG, hw=BIG)
        self.assertEqual(p["recommended"], "Q4_K")
        q4 = next(x for x in p["quants"] if x["quant"] == "Q4_K")
        self.assertEqual(q4["aliases"], ["Q4_K_M"])
        self.assertNotIn("imatrix", [x["quant"] for x in p["quants"]])
        self.assertEqual([Path(f["path"]).name for f in p["files"]],
                         ["Qwen4-35B-A3B-Q4_K-00001-of-00002.gguf", "Qwen4-35B-A3B-Q4_K-00002-of-00002.gguf", "mmproj-Qwen4-35B-A3B-Q8_0.gguf"])
        self.assertEqual(p["warnings"], [])

    def test_options_and_small_machine(self):
        p = M.plan(GGML_ORG, hw=BIG, want_mmproj=False, want_mtp=True)
        self.assertEqual(Path(p["files"][-1]["path"]).name, "mtp-Qwen4-35B-A3B-Q4_0.gguf")
        p = M.plan(GGML_ORG, hw=SMALL)
        self.assertEqual(p["recommended"], "Q2_K")  # 只有 Q2_K 放得下
        self.assertTrue(any("Q4_K" in w for w in p["warnings"]))
        p = M.plan(GGML_ORG, hw=SMALL, quant="Q8_0")
        self.assertEqual(p["quant"], "Q8_0")
        self.assertTrue(any("非常慢" in w for w in p["warnings"]))

    def test_trusted_and_repo_name(self):
        with self.assertRaises(ValueError):
            M.list_files("huggingface", "../etc")
        self.assertEqual(M.default_source("cn"), "modelscope")
        self.assertEqual(M.default_source("TW"), "huggingface")


class _Handler(BaseHTTPRequestHandler):
    data = b""
    honor_range = True
    fail_after = None  # 送出這麼多位元組後斷線（模擬網路中斷）

    def log_message(self, *a):
        pass

    def do_GET(self):
        start = 0
        rng = self.headers.get("Range")
        if rng and self.honor_range:
            start = int(rng.split("=")[1].split("-")[0])
            self.send_response(206)
        else:
            self.send_response(200)
        body = self.data[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.fail_after is not None and _Handler.fail_after < len(body):
            self.wfile.write(body[:_Handler.fail_after])
            _Handler.fail_after = None  # 只斷一次
            self.connection.close()
            return
        self.wfile.write(body)


class Download(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = os.urandom(3 * 2 ** 20 + 12345)
        _Handler.data = cls.data
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        port = cls.srv.server_address[1]
        cls.orig = M.file_url
        M.file_url = lambda source, repo, path: f"http://127.0.0.1:{port}/{path}"
        cls.file = {"path": "Qwen4-35B-A3B-Q4_K-00001-of-00001.gguf", "size": len(cls.data), "sha256": hashlib.sha256(cls.data).hexdigest()}

    @classmethod
    def tearDownClass(cls):
        M.file_url = cls.orig
        cls.srv.shutdown()

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=TMP))
        _Handler.honor_range, _Handler.fail_after = True, None

    def get(self, files=None):
        return M.download("huggingface", "x/y", files or [self.file], self.dir, {"cancel": False, "total": 0})

    def test_resume_from_partial(self):
        (self.dir / (self.file["path"] + ".part")).write_bytes(self.data[:1000000])
        p = self.get()
        self.assertEqual(Path(p).read_bytes(), self.data)
        self.assertFalse((self.dir / (self.file["path"] + ".part")).exists())

    def test_server_without_range_restarts(self):
        _Handler.honor_range = False
        (self.dir / (self.file["path"] + ".part")).write_bytes(self.data[:1000000])
        self.assertEqual(Path(self.get()).read_bytes(), self.data)

    def test_connection_drop_retries_and_resumes(self):
        _Handler.fail_after = 700000
        orig_sleep = M.time.sleep
        M.time.sleep = lambda s: None
        try:
            self.assertEqual(Path(self.get()).read_bytes(), self.data)
        finally:
            M.time.sleep = orig_sleep

    def test_complete_file_is_verified_and_corruption_redownloaded(self):
        self.get()
        f = self.dir / self.file["path"]
        b = bytearray(f.read_bytes())
        b[100] ^= 1
        f.write_bytes(bytes(b))
        self.get()
        self.assertEqual(f.read_bytes(), self.data)

    def test_wrong_hash_rejected(self):
        with self.assertRaises(RuntimeError):
            self.get([dict(self.file, sha256="0" * 64)])
        self.assertEqual(list(self.dir.iterdir()), [])  # 壞檔不留下

    def test_cancel_keeps_partial(self):
        job = {"cancel": True, "total": 0}
        with self.assertRaises(M.Cancelled):
            M.download("huggingface", "x/y", [self.file], self.dir, job)


if __name__ == "__main__":
    unittest.main()
