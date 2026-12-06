# 外掛工具

在這個資料夾放一個 `.py` 檔，裏面的工具就會出現在 Qwen 的工具列表裏。
不用重啟 Horizon：每輪對話開始時會檢查檔案有沒有改動，改了就自動重新載入。

- 檔名以 `_` 開頭的、子資料夾裏的（例如 `examples/`）不會載入；
- 檔名以 `.local.py` 結尾的不進 git 版本庫，適合放含有設備位址、帳號的私人外掛；
- 載入失敗的外掛會被跳過，錯誤會顯示在對話的通知裏，不影響其他工具。

## 寫法

```python
def my_tool(args, ctx):
    # args：模型傳來的參數（dict）
    # ctx：session、folder（會話資料夾）、emit（發通知）、stop（.is_set() 為真時盡快返回）、cfg、data_dir
    return "給模型看的結果文字"          # 也可以返回 (文字, extra)

TOOLS = [
    {
        "name": "my_tool",                # 英文和底線；不能和內建工具重名
        "description": "做什麼、什麼時候用", # 模型靠這段決定要不要調用，寫清楚
        "parameters": {                   # JSON Schema
            "type": "object",
            "properties": {"x": {"type": "number", "description": "……"}},
            "required": ["x"],
        },
        "confirm": False,                 # True：每次調用前彈確認卡片（動到真實設備的建議打開）
        "fn": my_tool,
    },
]
```

## 範例

`examples/robot_arm_sim.py`：模擬一隻平面二連桿機械臂（移動、夾爪、讀狀態、急停）。
要試用就把它複製到這個資料夾：

```powershell
Copy-Item plugins\examples\robot_arm_sim.py plugins\
```

它示範了接機器人時最重要的一點：**安全限制寫在程式碼裏，不靠模型自覺**。
工作範圍、單步最大移動距離、急停都在工具函數裏檢查，模型給出超範圍的指令會被直接拒絕並收到原因。
接真實設備時，把 `_send_to_robot()` 換成 ROS 2 / 序列埠 / 廠商 SDK 的調用，安全檢查保留。

## 注意

外掛和 Horizon 跑在同一個 Python 進程裏，可以做任何事。只放你自己寫的、或逐行看過的程式碼。
每多一個工具，模型每一步都要多讀一段工具說明；用不到的外掛移到 `examples/` 或改成 `_` 開頭停用。
