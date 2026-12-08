"""外掛工具：在 Horizon-Agents/plugins/ 放一個 .py 檔，裏面的工具就會出現在模型的工具列表裏。

外掛檔格式（完整說明和範例見 plugins/README.md、plugins/examples/）：

    TOOLS = [
        {
            "name": "robot_move",                      # 工具名（英文、底線），不能和內建工具重名
            "description": "把機械臂移到指定座標……",       # 寫清楚做什麼、什麼時候用，模型靠它決定要不要調用
            "parameters": {"type": "object", "properties": {...}, "required": [...]},  # JSON Schema
            "confirm": True,                           # 每次調用前彈確認卡片（動到真實設備的工具建議開）
            "desk": False,                             # True：一步一個動作的操作類工具，下一步沿用桌面操作的思考上限
                                                       #（computer.think_cap_tokens），避免每步長篇推演
            "think_cap": 0,                            # desk 工具專用的更緊的思考上限（tokens），0 = 用 computer 的
            "fn": robot_move,                          # def robot_move(args: dict, ctx: dict) -> str 或 (str, extra)
        },
    ]

ctx 裏有：session、folder（會話資料夾）、emit（發通知：ctx["emit"]({"type": "notice", "text": "..."})）、
stop（有 is_set()，長任務要定期檢查，使用者按停止時盡快返回）、cfg、data_dir、
tools（內建工具物件：例如 tools.t_computer(session, "click", ...) 點擊，沿用使用者確認和借用滑鼠的流程）。

- 檔名以 _ 開頭、或在子資料夾裏（例如 examples/）的不會載入；
- 每輪開始時檢查檔案修改時間，改了就重新載入，不用重啟 Horizon；
- 載入失敗的外掛會被跳過，錯誤顯示在通知和 data/logs/harness.log 裏，不影響其他工具。
外掛和 Horizon 跑在同一個 Python 進程裏，能做任何事 —— 只放你自己寫的或看過的程式碼。
"""
import importlib.util
import sys
import traceback
from pathlib import Path

from .config import ROOT

PLUGIN_DIR = ROOT / "plugins"
RESERVED = set()  # 內建工具名，由 tools.py 填入


class Plugins:
    def __init__(self, directory=PLUGIN_DIR):
        self.dir = Path(directory)
        self.tools = {}     # name -> {"spec", "fn", "confirm", "file"}
        self.errors = {}    # 檔名 -> 錯誤訊息
        self._mtimes = None

    def _scan(self):
        if not self.dir.is_dir():
            return {}
        return {f: f.stat().st_mtime_ns for f in sorted(self.dir.glob("*.py")) if not f.name.startswith("_")}

    def refresh(self):
        """檔案有變化才重新載入。返回 (是否有變化, 新出現的錯誤列表)。"""
        cur = self._scan()
        if cur == self._mtimes:
            return False, []
        self._mtimes = cur
        tools, errors = {}, {}
        for f in cur:
            try:
                mod_name = f"horizon_plugin_{f.stem}"
                spec = importlib.util.spec_from_file_location(mod_name, f)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
                for t in getattr(mod, "TOOLS", []):
                    name = t["name"]
                    if name in RESERVED:
                        raise ValueError(f"工具名 {name} 和內建工具重名")
                    if name in tools:
                        raise ValueError(f"工具名 {name} 和 {tools[name]['file']} 裏的重名")
                    if not callable(t.get("fn")):
                        raise ValueError(f"工具 {name} 缺少可調用的 fn")
                    params = t.get("parameters") or {"type": "object", "properties": {}}
                    tools[name] = {"spec": {"type": "function", "function": {
                        "name": name, "description": t.get("description", ""), "parameters": params}},
                        "fn": t["fn"], "confirm": bool(t.get("confirm")), "desk": bool(t.get("desk")),
                        "think_cap": int(t.get("think_cap") or 0), "file": f.name}
            except Exception as e:  # noqa: BLE001
                errors[f.name] = f"{type(e).__name__}: {e}"
                traceback.print_exc()
        new_errors = [f"{k}：{v}" for k, v in errors.items() if self.errors.get(k) != v]
        self.tools, self.errors = tools, errors
        return True, new_errors

    def specs(self):
        return [t["spec"] for _, t in sorted(self.tools.items())]

    def has(self, name):
        return name in self.tools

    def get(self, name):
        return self.tools[name]

    def call(self, name, args, ctx):
        out = self.tools[name]["fn"](args, ctx)
        if isinstance(out, tuple):
            return out
        if isinstance(out, str):
            return out, {}
        import json
        try:
            return json.dumps(out, ensure_ascii=False, indent=1, default=str), {}
        except (TypeError, ValueError):
            return str(out), {}

    def status(self):
        return {"dir": str(self.dir), "tools": {n: t["file"] for n, t in sorted(self.tools.items())}, "errors": self.errors}
