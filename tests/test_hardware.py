"""硬體偵測推薦、llama.cpp 構建選擇、首次設定的離線測試：用假的硬體資料，不需要模型、不連網。

    python -m unittest tests.test_hardware -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="horizon-hw-test-"))
os.environ.setdefault("HORIZON_DATA", str(TMP / "data"))
sys.path.insert(0, str(ROOT))

from harness import config as C  # noqa: E402
from harness import firstrun  # noqa: E402
from harness import hardware as HW  # noqa: E402
from harness import runtime as R  # noqa: E402


def hw(arch="x64", cpu=None, ram=32, gpus=()):
    return {"arch": arch, "ram_gb": ram, "gpus": list(gpus),
            "cpu": cpu or {"name": "CPU", "vendor": "intel", "physical": 8, "logical": 16, "p_cores": 0, "e_cores": 0}}


def gpu(vendor, name, vram, integrated=False, cuda_driver=None):
    return {"vendor": vendor, "name": name, "vram_gb": vram, "integrated": integrated, "cuda_driver": cuda_driver}


INTEL_HYBRID = {"name": "Intel(R) Core(TM) Ultra 9 275HX", "vendor": "intel", "physical": 24, "logical": 24, "p_cores": 8, "e_cores": 16}
RYZEN = {"name": "AMD Ryzen 7 7800X3D", "vendor": "amd", "physical": 8, "logical": 16, "p_cores": 0, "e_cores": 0}
ASSETS = [{"name": n, "browser_download_url": "https://example/" + n, "digest": "sha256:00"} for n in (
    "llama-b9000-bin-win-cuda-12.4-x64.zip", "llama-b9000-bin-win-cuda-13.1-x64.zip",
    "cudart-llama-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-13.1-x64.zip",
    "llama-b9000-bin-win-vulkan-x64.zip", "llama-b9000-bin-win-sycl-x64.zip", "llama-b9000-bin-win-hip-radeon-x64.zip",
    "llama-b9000-bin-win-cpu-x64.zip", "llama-b9000-bin-win-cpu-arm64.zip", "llama-b9000-bin-win-opencl-adreno-arm64.zip",
    "llama-b9000-bin-ubuntu-x64.zip", "llama-b9000-xcframework.zip")]


class Recommend(unittest.TestCase):
    def test_nvidia_16gb_laptop_matches_measured_settings(self):
        r = HW.recommend(hw(cpu=INTEL_HYBRID, ram=31.5, gpus=[gpu("intel", "Intel(R) Graphics", 2, True),
                                                               gpu("nvidia", "NVIDIA GeForce RTX 5080 Laptop GPU", 15.9, cuda_driver=621.01)]))
        self.assertEqual(r["backends"], ["cuda", "vulkan", "cpu"])
        self.assertEqual(r["gpu"]["vendor"], "nvidia")
        self.assertEqual(r["runtime"]["ctx_size"], 262144)
        self.assertEqual(r["runtime"]["threads"], 12)  # 8P + 16E/4，和實測最佳值一致
        self.assertEqual(r["runtime"]["batch_size"], 2048)
        self.assertAlmostEqual(r["runtime"]["cache_ram"], 5530, delta=50)
        self.assertEqual(r["warnings"], [])

    def test_amd_8gb_and_ryzen(self):
        r = HW.recommend(hw(cpu=RYZEN, ram=48, gpus=[gpu("amd", "AMD Radeon RX 7600", 8)]))
        self.assertEqual(r["backend"], "vulkan")
        self.assertIn("hip", r["backends"])
        self.assertEqual(r["runtime"]["ctx_size"], 131072)
        self.assertEqual(r["runtime"]["threads"], 8)
        self.assertEqual(r["runtime"]["batch_size"], 1024)
        # 8GB 顯存 + 32GB 記憶體 = 40GB，勉強放得下 33GB 權重：縮小上下文並提醒
        r = HW.recommend(hw(cpu=RYZEN, ram=32, gpus=[gpu("amd", "AMD Radeon RX 7600", 8)]))
        self.assertEqual(r["runtime"]["ctx_size"], 65536)
        self.assertTrue(any("勉強" in w for w in r["warnings"]))

    def test_intel_arc_discrete(self):
        r = HW.recommend(hw(cpu=INTEL_HYBRID, ram=32, gpus=[gpu("intel", "Intel(R) Arc(TM) B580 Graphics", 12)]))
        self.assertEqual(r["backends"], ["vulkan", "sycl", "cpu"])
        self.assertEqual(r["runtime"]["ctx_size"], 262144)

    def test_integrated_gpus(self):
        r = HW.recommend(hw(ram=64, gpus=[gpu("amd", "AMD Radeon 890M Graphics", 0.5, True)]))
        self.assertEqual((r["backend"], r["tier"], r["runtime"]["ctx_size"]), ("vulkan", "igpu", 131072))
        r = HW.recommend(hw(ram=64, gpus=[gpu("intel", "Intel(R) UHD Graphics 770", 0.1, True)]))
        self.assertEqual(r["backend"], "cpu")  # 舊內顯不如純 CPU
        r = HW.recommend(hw(ram=64, gpus=[gpu("intel", "Intel(R) Arc(TM) 140V GPU", 0.1, True)]))
        self.assertEqual(r["backend"], "vulkan")

    def test_cpu_only_and_low_memory(self):
        r = HW.recommend(hw(ram=64))
        self.assertEqual((r["backend"], r["runtime"]["ctx_size"]), ("cpu", 65536))
        r = HW.recommend(hw(ram=16, gpus=[gpu("nvidia", "NVIDIA GeForce RTX 3060", 8, cuda_driver=560.0)]))
        self.assertEqual(r["runtime"]["ctx_size"], 32768)
        self.assertTrue(any("放不下" in w for w in r["warnings"]))
        self.assertGreaterEqual(r["runtime"]["cache_ram"], 0)

    def test_arm64(self):
        r = HW.recommend(hw(arch="arm64", cpu={"name": "Snapdragon X Elite", "vendor": "qualcomm", "physical": 12, "logical": 12},
                            ram=32, gpus=[gpu("qualcomm", "Qualcomm(R) Adreno(TM) X1-85 GPU", 0, True)]))
        self.assertEqual(r["backends"], ["opencl", "cpu"])
        r = HW.recommend(hw(arch="arm64", ram=64, gpus=[gpu("nvidia", "NVIDIA GB10", 0, True)]))
        self.assertEqual(r["backends"][0], "cuda")

    def test_integrated_detection(self):
        self.assertFalse(HW._is_integrated("intel", "Intel(R) Arc(TM) A770 Graphics", 16, "x64"))
        self.assertTrue(HW._is_integrated("intel", "Intel(R) Arc(TM) Graphics", 0.1, "x64"))
        self.assertTrue(HW._is_integrated("amd", "AMD Radeon(TM) Graphics", 0.5, "x64"))
        self.assertFalse(HW._is_integrated("amd", "AMD Radeon RX 9070 XT", 16, "x64"))
        self.assertTrue(HW._is_integrated("nvidia", "NVIDIA N1X", 0, "arm64"))
        self.assertEqual(HW._nvidia_driver("32.0.15.8180"), 581.8)

    def test_describe(self):
        s = HW.describe(hw(cpu=INTEL_HYBRID, ram=31.5, gpus=[gpu("nvidia", "NVIDIA GeForce RTX 5080 Laptop GPU", 15.9)]))
        self.assertIn("RTX 5080", s)
        self.assertIn("32GB", s)


class Assets(unittest.TestCase):
    def names(self, *a, **k):
        return [x["name"] for x in HW.pick_assets(ASSETS, *a, **k)]

    def test_cuda_by_driver(self):
        self.assertEqual(self.names("cuda", "x64", 581.8), ["llama-b9000-bin-win-cuda-13.1-x64.zip", "cudart-llama-bin-win-cuda-13.1-x64.zip"])
        self.assertEqual(self.names("cuda", "x64", 560.0), ["llama-b9000-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"])
        self.assertEqual(self.names("cuda", "x64", None)[0], "llama-b9000-bin-win-cuda-12.4-x64.zip")
        self.assertEqual(self.names("cuda", "x64", 450.0), [])  # 驅動太舊

    def test_other_backends(self):
        self.assertEqual(self.names("vulkan", "x64"), ["llama-b9000-bin-win-vulkan-x64.zip"])
        self.assertEqual(self.names("hip", "x64"), ["llama-b9000-bin-win-hip-radeon-x64.zip"])
        rocm = [{"name": "llama-b13024-bin-win-rocm-10.0-x64.zip"}]  # 新版 llama.cpp 把 AMD 構建改名為 rocm-<版本>
        self.assertEqual([x["name"] for x in HW.pick_assets(rocm, "hip", "x64")], ["llama-b13024-bin-win-rocm-10.0-x64.zip"])
        self.assertEqual(self.names("sycl", "x64"), ["llama-b9000-bin-win-sycl-x64.zip"])
        self.assertEqual(self.names("cpu", "arm64"), ["llama-b9000-bin-win-cpu-arm64.zip"])
        self.assertEqual(self.names("opencl", "arm64"), ["llama-b9000-bin-win-opencl-adreno-arm64.zip"])
        self.assertEqual(self.names("vulkan", "arm64"), [])

    def test_pick_device(self):
        devs = [{"id": "Vulkan0", "name": "Intel(R) Graphics", "mib": 16000}, {"id": "Vulkan1", "name": "NVIDIA GeForce RTX 4070 Laptop GPU", "mib": 8000}]
        self.assertEqual(HW.pick_device(devs, gpu("nvidia", "NVIDIA GeForce RTX 4070 Laptop GPU", 8)), "Vulkan1")
        self.assertEqual(HW.pick_device(devs[:1], None), "")


class Setup(unittest.TestCase):
    def setUp(self):
        self.cfg_path = TMP / "config-test.json"
        self.old = C.CONFIG_PATH
        C.CONFIG_PATH = self.cfg_path
        firstrun.C.CONFIG_PATH = self.cfg_path

    def tearDown(self):
        C.CONFIG_PATH = self.old
        self.cfg_path.unlink(missing_ok=True)

    def test_problems_and_apply(self):
        cfg = C.load()
        cfg["runtime"]["llama_server"] = str(TMP / "missing.exe")
        self.assertIn("還沒有 config.json", firstrun.problems(cfg))
        mdir = TMP / "Qwen4-35B-A3B-Q4_K_M"
        mdir.mkdir(exist_ok=True)
        model = mdir / "Qwen4-35B-A3B-Q4_K-00001-of-00002.gguf"
        model.write_bytes(b"x")
        (mdir / "Qwen4-35B-A3B-Q4_K-00002-of-00002.gguf").write_bytes(b"yy")
        (mdir / "mmproj-Qwen4-35B-A3B-Q8_0.gguf").write_bytes(b"z")
        self.assertTrue(HW.is_target_model(model))
        self.assertFalse(HW.is_target_model(TMP / "other-7b.gguf"))
        self.assertAlmostEqual(HW.model_size_gb(model) * 2 ** 30, 3)
        cfg["runtime"]["extra_args"] = ["--cache-ram", "5530", "--n-cpu-moe", "4"]
        firstrun.apply(cfg, model=str(model), region="tw", tune=True)
        saved = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["security"]["declared_region"], "TW")
        self.assertTrue(saved["runtime"]["mmproj"].endswith("mmproj-Qwen4-35B-A3B-Q8_0.gguf"))
        self.assertTrue(saved["runtime"]["use_vision"])
        self.assertEqual(saved["runtime"]["extra_args"], ["--n-cpu-moe", "4"])  # 舊的 --cache-ram 移到 runtime.cache_ram
        self.assertGreater(saved["runtime"]["threads"], 0)
        self.assertNotIn("還沒有選擇模型檔", firstrun.problems(cfg))

    def test_build_args(self):
        cfg = C.load()
        exe = TMP / "llama-server.exe"
        exe.write_bytes(b"")
        model = TMP / "m.gguf"
        model.write_bytes(b"")
        cfg["runtime"].update(llama_server=str(exe), model="", threads=0, device="", cache_ram=0, ctx_size=131072, extra_args=[])
        with self.assertRaises(FileNotFoundError):
            R.build_args(cfg)
        cfg["runtime"]["model"] = str(model)
        a = R.build_args(cfg)
        self.assertEqual(a[a.index("--cache-ram") + 1], str(HW.cache_ram_mib(131072)))
        self.assertGreater(int(a[a.index("-t") + 1]), 1)
        self.assertNotIn("-dev", a)
        cfg["runtime"].update(device="Vulkan1", threads=6, extra_args=["--cache-ram", "1000"])
        a = R.build_args(cfg)
        self.assertEqual(a[a.index("-dev") + 1], "Vulkan1")
        self.assertEqual(a[a.index("-t") + 1], "6")
        self.assertEqual(a.count("--cache-ram"), 1)

    def test_profiles(self):
        cfg = C.load()
        cfg["runtime"].update(ctx_size=262144, batch_size=2048, ubatch_size=2048)
        cfg["budget"]["l1_tokens"] = 262144
        opts = R.profiles(cfg, max_ctx=262144)
        self.assertEqual([(o["ctx_size"], o["ubatch_size"]) for o in opts],
                         [(262144, 2048), (262144, 1024), (196608, 2048), (131072, 2048), (65536, 2048)])
        # 用滿上下文的 L1 預算跟著縮放；手動調小的不會被放大
        R.apply_profile(cfg, 131072, 2048)
        self.assertEqual((cfg["runtime"]["ctx_size"], cfg["budget"]["l1_tokens"]), (131072, 131072))
        R.apply_profile(cfg, 262144, 2048)
        self.assertEqual(cfg["budget"]["l1_tokens"], 262144)
        cfg["budget"]["l1_tokens"] = 65536
        R.apply_profile(cfg, 131072, 2048)
        self.assertEqual(cfg["budget"]["l1_tokens"], 65536)
        # 推薦 128K 的機器不列更長的檔位，但目前設定的值總會列出來
        cfg["runtime"].update(ctx_size=131072, batch_size=1024, ubatch_size=1024)
        self.assertEqual([o["ctx_size"] for o in R.profiles(cfg, max_ctx=131072)], [131072, 131072, 65536])
        cfg["runtime"]["ctx_size"] = 100000
        self.assertIn({"ctx_size": 100000, "ubatch_size": 1024}, R.profiles(cfg, max_ctx=65536))


if __name__ == "__main__":
    unittest.main()
