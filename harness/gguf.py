"""讀 GGUF 檔頭的中繼資料（只用標準庫）：用來辨認模型是不是 Qwen4-35B-A3B，不靠檔名。

只讀到需要的鍵就停：general.* 和架構參數排在前面，tokenizer.* 的大陣列（詞表，幾 MB）不讀。
格式：https://github.com/ggml-org/ggml/blob/master/docs/gguf.md
"""
import re
import struct
from pathlib import Path

MAGIC = b"GGUF"
# 值的類型編號 → struct 格式（字串 = 8、陣列 = 9 另外處理）
_SCALAR = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


class GGUFError(Exception):
    pass


class _Reader:
    def __init__(self, f):
        self.f = f

    def read(self, n):
        b = self.f.read(n)
        if len(b) != n:
            raise GGUFError("檔案在檔頭中途結束")
        return b

    def u32(self):
        return struct.unpack("<I", self.read(4))[0]

    def u64(self):
        return struct.unpack("<Q", self.read(8))[0]

    def string(self, limit=1 << 20):
        n = self.u64()
        if n > limit:
            self.f.seek(n, 1)
            return None
        return self.read(n).decode("utf-8", "replace")

    def value(self, t, keep=True):
        if t in _SCALAR:
            fmt = "<" + _SCALAR[t]
            return struct.unpack(fmt, self.read(struct.calcsize(fmt)))[0]
        if t == 8:
            return self.string() if keep else self._skip_string()
        if t == 9:
            et, n = self.u32(), self.u64()
            if et in _SCALAR:
                size = struct.calcsize("<" + _SCALAR[et]) * n
                if not keep or n > 4096:
                    self.f.seek(size, 1)
                    return n
                return [self.value(et) for _ in range(n)]
            for _ in range(n):  # 字串陣列（詞表）：只能一個個跳過
                self.value(et, keep=False)
            return n
        raise GGUFError(f"未知的值類型 {t}")

    def _skip_string(self):
        self.f.seek(self.u64(), 1)


def read_meta(path, stop_prefix="tokenizer."):
    """返回 {鍵: 值}。遇到 stop_prefix 開頭的鍵就停（後面都是詞表等大資料）。"""
    with open(path, "rb") as f:
        r = _Reader(f)
        if r.read(4) != MAGIC:
            raise GGUFError("不是 GGUF 檔")
        version = r.u32()
        if version < 2:
            raise GGUFError(f"GGUF v{version} 太舊")
        n_tensors, n_kv = r.u64(), r.u64()
        meta = {"_version": version, "_tensors": n_tensors}
        for _ in range(n_kv):
            key = r.string()
            t = r.u32()
            if stop_prefix and key and key.startswith(stop_prefix):
                break
            meta[key] = r.value(t)
        return meta


def describe(meta):
    """把中繼資料整理成介面用的欄位。"""
    arch = meta.get("general.architecture") or ""
    g = lambda k: meta.get(f"{arch}.{k}")  # noqa: E731
    return {
        "arch": arch,
        "name": meta.get("general.name") or "",
        "basename": meta.get("general.basename") or "",
        "size_label": meta.get("general.size_label") or "",
        "finetune": meta.get("general.finetune") or "",
        "file_type": meta.get("general.file_type"),
        "layers": g("block_count"),
        "experts": g("expert_count"),
        "experts_used": g("expert_used_count"),
        "context": g("context_length"),
        "split_count": meta.get("split.count"),
        "split_no": meta.get("split.no"),
        "source": meta.get("general.source.url") or meta.get("general.source.huggingface.repository") or meta.get("general.repo_url") or "",
        "quantized_by": meta.get("general.quantized_by") or "",
    }


def is_qwen4_35b_a3b(info):
    """名稱 / 基名裏有 Qwen4，而且規模是 35B-A3B（大小標籤或名稱裏寫的）。"""
    text = " ".join(str(info.get(k) or "") for k in ("name", "basename", "size_label", "finetune")).lower()
    qwen4 = bool(re.search(r"qwen[-_ ]?4", text)) or info.get("arch", "").lower().startswith("qwen4")
    size = bool(re.search(r"35b[-_ ]?a3b", text.replace(" ", ""))) or (
        "35b" in text and str(info.get("experts_used") or "") and "a3b" in text)
    return qwen4 and size


def identify(path):
    """讀檔頭辨認模型。返回 (是不是 Qwen4-35B-A3B, 說明欄位)；不是 GGUF 或讀不了時返回 (None, {"error": …})。"""
    try:
        info = describe(read_meta(path))
    except (OSError, GGUFError, struct.error, UnicodeError) as e:
        return None, {"error": str(e)}
    return is_qwen4_35b_a3b(info), info


def is_projector(info):
    return info.get("arch") == "clip" or "mmproj" in (info.get("name") or "").lower()


if __name__ == "__main__":
    import json
    import sys
    for p in sys.argv[1:]:
        ok, info = identify(Path(p))
        print(p, ok, json.dumps(info, ensure_ascii=False))
