"""範例外掛：模擬一隻平面二連桿機械臂。複製到 plugins/ 就會載入（examples/ 裏的不會）。

示範兩件事：
1. 外掛的寫法：TOOLS 列表 + 每個工具一個函數 fn(args, ctx)；
2. 安全層寫在程式碼裏，不靠模型自覺：工作範圍、單步最大移動距離、急停，都在這裏檢查，模型繞不過去。
   接真實機器人時，把 _send_to_robot() 換成你的 ROS 2 / 序列埠 / SDK 調用，安全檢查保留。
"""
import math
import time

L1, L2 = 0.30, 0.25            # 兩節連桿長度（公尺）
REACH_MIN, REACH_MAX = 0.08, L1 + L2 - 0.01
MAX_STEP = 0.10                # 單次指令最多移動 10 公分
Y_MIN = 0.0                    # 不允許伸到桌面以下

_state = {"x": 0.30, "y": 0.20, "gripper": "open", "estop": False, "log": []}


def _ik(x, y):
    """逆運動學：末端座標 → 兩個關節角（度）。"""
    d = (x * x + y * y - L1 * L1 - L2 * L2) / (2 * L1 * L2)
    t2 = math.acos(max(-1.0, min(1.0, d)))
    t1 = math.atan2(y, x) - math.atan2(L2 * math.sin(t2), L1 + L2 * math.cos(t2))
    return round(math.degrees(t1), 1), round(math.degrees(t2), 1)


def _send_to_robot(j1, j2, gripper):
    """真實機器人在這裏下指令。模擬版只記錄。"""
    _state["log"].append({"t": time.strftime("%H:%M:%S"), "j1": j1, "j2": j2, "gripper": gripper})


def move_to(args, ctx):
    if _state["estop"]:
        return "拒絕：急停已觸發。需要使用者確認現場安全後調用 reset_estop。"
    x, y = float(args["x"]), float(args["y"])
    r = math.hypot(x, y)
    if not (REACH_MIN <= r <= REACH_MAX) or y < Y_MIN:
        return f"拒絕：目標 ({x:.3f}, {y:.3f}) 超出工作範圍（半徑 {REACH_MIN}–{REACH_MAX:.2f} m，y ≥ {Y_MIN}）。"
    step = math.hypot(x - _state["x"], y - _state["y"])
    if step > MAX_STEP:
        return (f"拒絕：一次移動 {step:.3f} m，超過單步上限 {MAX_STEP} m。"
                f"請拆成幾步，每步不超過 {MAX_STEP} m（目前位置 ({_state['x']:.3f}, {_state['y']:.3f})）。")
    j1, j2 = _ik(x, y)
    _send_to_robot(j1, j2, _state["gripper"])
    _state.update(x=x, y=y)
    return f"已移動到 ({x:.3f}, {y:.3f})，關節角 j1={j1}°, j2={j2}°。"


def gripper(args, ctx):
    if _state["estop"]:
        return "拒絕：急停已觸發。"
    _state["gripper"] = "closed" if args.get("close") else "open"
    _send_to_robot(*_ik(_state["x"], _state["y"]), _state["gripper"])
    return f"夾爪已{'閉合' if args.get('close') else '張開'}。"


def get_state(args, ctx):
    s = {k: v for k, v in _state.items() if k != "log"}
    s["joints"] = _ik(_state["x"], _state["y"])
    s["recent_commands"] = _state["log"][-5:]
    return s


def estop(args, ctx):
    _state["estop"] = True
    if ctx.get("emit"):
        ctx["emit"]({"type": "notice", "text": "機械臂急停已觸發"})
    return "急停已觸發，所有動作指令都會被拒絕。"


def reset_estop(args, ctx):
    _state["estop"] = False
    return "急停已解除。"


_XY = {"type": "object", "properties": {"x": {"type": "number", "description": "公尺，向右為正"},
                                        "y": {"type": "number", "description": "公尺，向上為正，必須 ≥ 0"}},
       "required": ["x", "y"]}

TOOLS = [
    {"name": "arm_move_to", "fn": move_to, "parameters": _XY,
     "description": f"把模擬機械臂末端移到 (x, y)。單步最多移動 {MAX_STEP} m，遠的目標要拆成多步；超出範圍或急停時會被拒絕。"},
    {"name": "arm_gripper", "fn": gripper,
     "parameters": {"type": "object", "properties": {"close": {"type": "boolean", "description": "true 閉合，false 張開"}}, "required": ["close"]},
     "description": "張開或閉合夾爪。"},
    {"name": "arm_state", "fn": get_state, "parameters": {"type": "object", "properties": {}},
     "description": "讀取機械臂目前位置、關節角、夾爪狀態、急停狀態和最近的指令。動作前後都應該先看狀態。"},
    {"name": "arm_estop", "fn": estop, "parameters": {"type": "object", "properties": {}},
     "description": "急停：立刻禁止所有動作。發現任何異常時調用。"},
    {"name": "arm_reset_estop", "fn": reset_estop, "parameters": {"type": "object", "properties": {}}, "confirm": True,
     "description": "解除急停。只有在使用者確認安全後才能調用（會彈確認卡片）。"},
]
