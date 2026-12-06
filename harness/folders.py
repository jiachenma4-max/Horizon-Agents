"""工作資料夾：資訊、原生選擇對話框、指示檔（HORIZON.md）。"""
import subprocess
import sys
from pathlib import Path

INSTR_NAMES = ("HORIZON.md", "AGENTS.md")
INSTR_MAX_CHARS = 12000

TEMPLATE = """# 專案指示

這個檔案會在每次對話時放進 Horizon 的系統提示（L1 鎖定區最前面），寫給模型看。

## 專案簡介
- 這個資料夾是做什麼的：

## 約定
- 回答語言：
- 程式碼風格：
- 不要動的檔案 / 目錄：

## 常用命令與路徑
-
"""


def info(path):
    p = Path(path)
    instr = next((n for n in INSTR_NAMES if (p / n).is_file()), None)
    return {"path": str(p), "name": p.name or str(p), "parent": str(p.parent) if p.parent != p else "",
            "exists": p.is_dir(), "instructions": instr}


def read_instructions(folder):
    if not folder:
        return None, ""
    for n in INSTR_NAMES:
        f = Path(folder) / n
        if f.is_file():
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return None, ""
            if len(text) > INSTR_MAX_CHARS:
                text = text[:INSTR_MAX_CHARS] + f"\n……（{n} 過長，只載入前 {INSTR_MAX_CHARS} 字）"
            return str(f), text
    return None, ""


PICK_SCRIPT = r"""
import sys, tkinter as tk
from tkinter import filedialog
root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True)
p = filedialog.askdirectory(initialdir=sys.argv[1] if len(sys.argv) > 1 else None, title='選擇工作資料夾', mustexist=True)
root.destroy()
sys.stdout.buffer.write((p or '').encode('utf-8'))
"""


def pick(initial=None):
    """彈出 Windows 原生資料夾對話框（獨立進程，不阻塞服務）。取消時返回 None。"""
    args = [sys.executable, "-I", "-c", PICK_SCRIPT] + ([initial] if initial else [])
    r = subprocess.run(args, capture_output=True, timeout=600)
    p = r.stdout.decode("utf-8", "replace").strip()
    return str(Path(p)) if p else None


def reveal(path):
    subprocess.Popen(["explorer", str(Path(path))])
