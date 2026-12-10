# Horizon Agents

給 **Qwen4-35B-A3B**（Q4_K_M + 視覺 mmproj，MTP 可選）專門適配的本地 harness。
它有四級記憶和虛擬上下文調度，介面仿 Claude Code。核心只用 Python 標準庫；讀 PDF / Office 文件等功能用可選套件。

[English README](README.en.md) · 授權：[GPL-3.0](LICENSE) · [第三方軟體與授權](THIRD_PARTY_NOTICES.md)

> **只支援 Qwen4-35B-A3B。** 思考開關、對話模板（`--jinja` + Qwen4 模板的 `enable_thinking` / `reasoning_effort`）、
> KV 快取和上下文預算、MTP 和視覺模組的處理，都是按這個模型實測調出來的。換成其他模型多半能啟動，但不保證能正常工作，也不在支援範圍內。

## 硬體支援

| 類別 | 支援 | 推理後端（自動選擇） |
|---|---|---|
| NVIDIA 顯示卡 | GeForce / RTX / 工作站卡 | CUDA（按驅動版本選 CUDA 12 或 13 構建），備選 Vulkan |
| AMD 顯示卡 | Radeon 獨顯、Ryzen 內顯（780M / 890M / Strix Halo 等） | Vulkan，備選 HIP（ROCm） |
| Intel 顯示卡 | Arc 獨顯（A / B 系列）、Arc 內顯（Core Ultra） | Vulkan，備選 SYCL；較舊的 UHD / Iris Xe 內顯改用純 CPU |
| Intel CPU | 含 P 核 / E 核混合架構（12 代以後、Core Ultra） | 線程數 = P 核 + E 核 / 4 |
| AMD CPU | Ryzen / Threadripper | 線程數 = 物理核心數（最多 16） |
| ARM64 CPU | NVIDIA、Qualcomm Snapdragon | 有 ARM64 GPU 構建時用它（CUDA / Vulkan / Adreno OpenCL），否則純 CPU |

**記憶體需求**：模型權重約 33GB。顯存放不下的 MoE 專家權重由 llama-server 的 `--fit` 自動留在記憶體、交給 CPU 計算，
所以「顯存 + 記憶體」至少要 48GB（例如 16GB 顯存 + 32GB 記憶體）。上下文長度按顯存自動推算：12GB 以上 256K、8GB 128K、更少或純 CPU 64K。

## 安裝

**用安裝程式（推薦）**：從 Releases 下載 `HorizonAgents-Setup.exe`，三步：

1. 選安裝位置（預設在你自己的使用者資料夾，不需要管理員權限）和所在地區（中國大陸會自動改用國內鏡像下載）；
2. 安裝程式會先找電腦上已有的 **Python 3.10+** 和 **Node.js 18+**，有就直接用，沒有就下載官方版本（只給 Horizon 用，不改系統 PATH）；
   再按你的顯示卡下載對應的 **llama.cpp** 官方構建和溫度感測元件 **LibreHardwareMonitor**，按硬體推算參數；
3. 第一次打開 Horizon 時會顯示「硬體與模型設定」頁：它會自動找到電腦上已有的 Qwen4-35B-A3B；沒有的話，在頁面上直接下載（見下方「模型」），就能開始用。

安裝程式按 Windows 的顯示語言用繁體中文、简体中文或 English（歡迎頁可以切換，也可以用 `HorizonAgents-Setup.exe /lang=zh-Hans` 指定），並把同一種語言設為 Horizon 介面的預設語言；之後在介面右欄「介面語言」隨時可以換。

下載的檔案都會校驗：Python 安裝檔驗證 Python Software Foundation 的數位簽章；Node.js 按官方 SHASUMS256.txt；llama.cpp 按 GitHub 提供的 SHA256。

## 模型

Horizon 只支援 **Qwen4-35B-A3B**。推薦用 llama.cpp 官方組織發佈的 [`ggml-org/Qwen4-35B-A3B-GGUF`](https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF)
的 **Q4_K**（三個分卷共約 30.7GB）+ 視覺 **mmproj Q8_0**（0.6GB）；MTP 草稿模型可選。Horizon 的參數都是用這一份實測的。

**自動辨認**：設定頁會在常見位置（下載資料夾、`models\`、LM Studio / Hugging Face / ModelScope 的快取、Ollama）
和每個固定磁碟往下 3 層找 GGUF，**讀檔頭**判斷是不是 Qwen4-35B-A3B（看模型名稱、架構、專家數），改過檔名也認得出來；
同一資料夾裏的 mmproj 和 MTP 也用檔頭確認後自動帶上。找不到時可以按「瀏覽…」手動選。

**沒有就直接下載**（設定頁 →「下載模型」）：

- 來源：Hugging Face 或 ModelScope（魔搭）。兩邊都是同一個 `ggml-org` 倉庫；地區選中國大陸時預設用 ModelScope。
- 版本：按你的顯存 + 記憶體推薦。放得下 Q4_K 就用 Q4_K；放不下會改推薦更小的量化，並提醒「不是 Horizon 實測用的版本」。
- 會先列出要下載的檔案、總大小和磁碟剩餘空間；空間不夠就不開始。
- **斷點續傳**：網路中斷會自動重試；按「暫停」或關掉程式後，下次從斷點繼續。
- **逐檔 SHA256 校驗**（用倉庫提供的校驗值）：對不上就刪掉重下，壞檔不會留下來。下載完自動填進設定。
- 「搜尋其他倉庫」可以選 unsloth、bartowski、lmstudio-community 等知名量化者的版本；去審查、蒸餾、合併過的改版會標成「非官方改版」並提示。

命令列：`python -m harness setup --download-model`（可加 `--quant Q4_K`、`--source modelscope`），再執行一次會從斷點繼續。
模型預設存到安裝目錄的 `models\`（不進版本庫）。

**從原始碼執行**：

```powershell
git clone <本倉庫> Horizon-Agents; cd Horizon-Agents
python -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt   # 讀文件用；只想先跑起來可以跳過
.venv\Scripts\python -m harness setup --region TW        # 偵測硬體、下載對應顯卡的 llama.cpp、寫 config.json
.venv\Scripts\python -m harness --start-model             # 打開 http://127.0.0.1:8765/，在設定頁選模型
```

`python -m harness hardware` 會印出偵測到的 CPU / GPU / 記憶體和推薦參數。個人設定存在 `config.json`（不進版本庫），範本是 `config.example.json`。
自己編譯啟動器和安裝程式：`launcher\build.cmd`、`installer\build.cmd`（都用 Windows 自帶的 .NET Framework 編譯器）。

```
瀏覽器 UI（Claude Code 風格）
   │  HTTP / SSE
Harness Controller（harness/，Python）
   ├─ 上下文調度   budget.py     L1 組裝 + 硬性 token 預算
   ├─ 壓縮 / 淘汰  compactor.py  舊輪次 → 階段摘要 + 原文進 L2
   ├─ 工具         tools.py      記憶工具 ×8 + 計劃 + 檔案 ×4 + 讀文件 + 看圖
   ├─ 文件解析     docreader.py  PDF / Word / Excel / PPT / 文字檔 → 帶結構的 Markdown
   ├─ 智能體迴圈   agent.py
   └─ 存儲         store.py      SQLite + FTS5 trigram（中文可直接檢索）
   │  本機 HTTP（127.0.0.1:8080）
llama-server.exe（官方 llama.cpp，按顯卡選 CUDA / Vulkan / HIP / SYCL / CPU 構建，由 harness 自動拉起）
   │
Qwen4-35B-A3B GGUF 權重（+ 按需載入的視覺 mmproj，可選 MTP）
```

## 啟動

雙擊桌面上的 **Horizon Agents** 捷徑（或資料夾裡的 `Horizon.exe`）。它會：
1. 在背景啟動 harness 和 llama-server，不顯示命令行視窗，約 15–20 秒就緒；
2. 用 Edge 的應用模式打開介面，像一個獨立的桌面程式；
3. 在右下角系統匣常駐一個圖示：
   - **雙擊**：重新打開視窗（關掉視窗後模型還在背景運行，隨時可以再打開）；
   - **右鍵 →「退出（停止模型，釋放記憶體）」**：停掉模型，釋放約 16GB 記憶體和 14GB 顯存。

已經在運行時再雙擊捷徑，只會打開視窗，不會重複啟動。
備用方式：雙擊 `啟動.cmd`，會帶命令行視窗，方便看輸出。
啟動器原始碼在 `launcher/`，改完執行 `launcher\build.cmd` 重新編譯（用 Windows 自帶的 .NET 編譯器）。

## 工作資料夾

和 Claude Code 一樣，每個會話都綁定一個工作資料夾：
- **新對話**會先顯示資料夾選擇頁，列出最近用過的資料夾，也可以點「選擇資料夾…」彈出 Windows 原生對話框；輸入框左下角也能切換資料夾。發出第一條消息時才真正建立會話。
- **左欄**按資料夾分組。**同一資料夾下的會話共享 L2 專案記憶**。
- **指示檔**：資料夾裡的 `HORIZON.md`（或 `AGENTS.md`）會放進系統提示，寫這個專案的背景、約定、不要動的檔案等。在新對話頁點「新增指示」，或在右欄點「指示」來編輯。
- 檔案工具的相對路徑以工作資料夾為準，工作資料夾自動加入可存取範圍。
- **自動命名**：第一輪結束後，模型會給會話起一個不超過 14 字的短標題。

## 參考性能（開發用的機器：RTX 5080 Laptop 16GB + 32GB DDR5，llama.cpp b13002，256K 上下文）

| 項目 | 數值 |
|---|---|
| 載入時間 | 約 10 秒 |
| 生成速度 | 約 55 tokens/s |
| 預填速度（熱） | 約 900–1400 tokens/s（ubatch 2048） |
| 預填速度（冷，剛載入） | 約 100–150 tokens/s，所以載入後會自動預熱 |
| 前綴快取 | 系統提示 + 工具定義約 2000 tokens，跨輪、跨會話都能命中 |
| 顯存 / 記憶體 | 顯存約 14.3GB；llama-server 佔 RAM 約 16GB（載入視覺模組時約 18GB） |

**為什麼記憶體和 CPU 佔用很高**：模型有 33GB，16GB 顯存放不下。`--fit` 會把注意力層、共享專家、KV 快取放在 GPU，剩下的路由專家權重留在記憶體，**由 CPU 計算**（每個 token 每層只激活 256 個專家中的 8 個）。生成時 CPU 忙是這種「GPU + CPU 混合推理」的正常表現；閒置時 CPU 會回落，但記憶體一直佔著。

### 線程數（在上面那台 Ultra 9 275HX 上實測；預設按 CPU 自動推算，這台算出來是 12）

| 線程 | 生成 | 預填 | CPU 平均佔用 |
|---|---|---|---|
| 24（llama.cpp 預設） | 55.4 t/s | 1396 t/s | 56% |
| 16 | 55.9 t/s | 1306 t/s | 41% |
| **12（採用）** | **56.3 t/s** | 1215 t/s | **41%** |
| 8（綁定性能核） | 41.2 t/s | 1167 t/s | 32% |

12 線程以上，生成速度不再提升，瓶頸在記憶體頻寬；只用 8 個性能核反而慢 25%。

### 視覺模組按需載入

平時不載入 mmproj（放在 SSD 上），省下約 0.6GB 顯存和 2GB 記憶體，讓更多專家權重留在 GPU：
- 某一輪出現**新圖片**（上傳或 `view_image`）時，Harness 會先保存主對話的 KV 快取，帶視覺模組重啟 llama-server，再恢復快取。實測約 18 秒，之後第一次預填是冷的，所以第一張圖總共要等約 40 秒；
- 視覺模組閒置 `vision_idle_minutes`（10 分鐘）後自動卸載，約 12 秒；
- 沒載入時，歷史裡的舊圖片會換成佔位文字，不會觸發重新載入；
- 右欄「視覺」一行會顯示目前狀態和剩餘的卸載時間。

### MTP（預設關閉）

接受率只有 30–45%，而且 MTP 頭要佔約 1GB 顯存，會把更多專家擠到 CPU，開了反而更慢：

| 配置 | 預填 | 生成 |
|---|---|---|
| ubatch 2048，不開 MTP（預設） | 871 t/s | 51.4 t/s |
| ubatch 2048 + MTP n=2 | 954 t/s | 38.6 t/s |
| ubatch 2048 + MTP n=3 | 941 t/s | 36.2 t/s |
| ubatch 1024 + MTP n=3 | 604 t/s | 50.8 t/s |

（MTP 表是帶視覺模組、24 線程時測的。）想自己試，就把 `runtime.use_mtp` 改成 `true`。

### 上下文方案（輸入框下方「上下文」選單）

上下文越短，KV 快取和計算緩衝佔的顯存越少，`--fit` 就能把更多專家權重留在 GPU，生成越快。
輸入框下方的「上下文」選單可以隨時切換（會重啟模型，約 20 秒；模型正在處理任務時不能切換）。L1 預算原本用滿上下文的話會跟著調整。
選單只列出不超過這台硬體推薦值的檔位。

| 方案（12 線程，生成 400 tokens，取預熱後兩次） | 生成 | 顯存 |
|---|---|---|
| 256K（最長，預設） | 約 54 t/s | 14.25GB |
| 256K · 小批次（ubatch 1024；預填會降到約 600 t/s） | 約 59 t/s | 14.14GB |
| 192K | 約 61 t/s | 14.18GB |
| 128K | 約 65 t/s | 14.22GB |

64K 檔位沒有實測。llama-server 啟動時會建議 `--load-mode none`（不用 mmap）。實測生成只快 1–3 t/s，
但程序的私有記憶體從約 16.6GB 漲到約 29GB，系統認可記憶體幾乎用滿，所以 Horizon 不預設開啟。

## Qwen 的工作區（仿 Claude Code 的記憶檔案）

`data/workspace/` 是 Qwen 自己的地盤（右欄「工作區」可以直接在檔案總管打開）：

```
memory/global/MEMORY.md            全局記憶索引（跨專案：你的偏好、通用經驗）
memory/global/*.md                 每條記憶一個檔案，帶 frontmatter（name / description / type / tags）
memory/projects/<資料夾>-<雜湊>/    每個工作資料夾一份專案記憶（決策、約定、實驗結果、踩過的坑）
notes/  scratch/                   筆記、計劃、草稿
```

- `memory_write` 會建檔並登記到 `MEMORY.md`；兩份索引每輪都放進 L1 鎖定區，模型需要細節時再 `fs_read`；
- 記憶檔案自動同步進全文索引（全局 → L3，專案 → L2），`memory_search` 可以搜到；
- 你也可以直接用記事本修改或刪除這些檔案，下一輪生效。

## 雲端協作（Local First，Cloud Optional）

本地 Qwen4 是常駐核心，Claude / GPT 是外部算力擴展。雲端不參與主迴圈，只作為「顧問」：Qwen 遇到沒把握的問題時，調用 `ask_cloud` 請教。
即使雲端全部不可用，記憶、專案、工具和任務執行都照常運行。

在右欄「雲端協作 → 設定」裏：
1. 填寫**實際所在**的國家 / 地區代碼；
2. 勾選要用的服務商，填入 API Key（用 Windows DPAPI 加密保存，只有你這個 Windows 帳戶能解密；也可以用環境變數 `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`）；
3. 點「保存並重新預檢」。GPT 的模型從預檢取得的模型列表裏選。

需要安裝官方 SDK：Claude 用 `anthropic`，GPT 用 `openai`（後者已安裝）。

**Codex（不需要 API Key）**：直接調用本機的 Codex CLI，用你的 ChatGPT 訂閱登入（`codex login`），用量算在訂閱額度裏。每次請教都是一次獨立的 `codex exec`，並且鎖死成「只回答」：
- 關閉 shell、瀏覽器、computer use、外掛、apps，不能執行命令或操作電腦；
- 唯讀沙盒，工作目錄是空資料夾 `data/codex-consult`；
- `--ephemeral`，會話不保存；答案讀完即刪。
實測一次請教約 25–30 秒。和 Claude / GPT 一樣要經過預檢、地區策略、隱私遮罩、你的確認和熔斷。

有系統代理時，網路預檢會經代理做 HTTPS 檢查，和 SDK、Codex 走同一條路。

### Qwen 怎麼請教 / 委託 Codex

```
使用者提問 → Qwen（本地）判斷
   ├─ 自己能做 → 直接做（大多數情況）
   ├─ 沒把握的知識 / 推理 → ask_cloud(question, context, reason)      顧問模式：Codex 只回答，不能動任何東西
   └─ 畫圖 / GIF / 素材   → codex_create(task, reason)                創作模式：Codex 能執行命令，但只能寫入一個輸出資料夾
                               │
Harness 關卡（確定性程式碼）：預檢通過? → 地區? → 隱私遮罩 → 對話裏彈出確認卡片 → 熔斷 / 限流 → 稽核日誌
                               │
codex exec（獨立進程，--ephemeral）
   顧問：唯讀沙盒 + 空資料夾 + 關閉 shell / 瀏覽器 / computer use / 外掛
   創作：workspace-write 沙盒（只能寫 data/workspace/codex-out/<時間>/）+ 內建 image_gen + 本機 Pillow；仍關閉瀏覽器 / computer use / 外掛
                               │
結果作為工具結果交回 Qwen → Qwen 整合後回答使用者
創作產出的圖片 / GIF / 影片直接顯示在對話裏（工具調用行下方），點擊放大；Qwen 也能用 view_image 檢查效果
```

- 兩個工具只有在 Codex 通過預檢、且會話沒開「僅本地」時，才會出現在 Qwen 的工具列表裏；
- 創作模式的進度（執行了什麼命令、正在生成圖片）會即時以通知顯示；單次上限 15 分鐘（`cloud.providers.codex.create_timeout`）；
- 產出檔案留在 Qwen 的工作區，之後的對話也能引用。Claude 預設模型 `claude-opus-5-5`，effort 設為 `high`，並開啟伺服器端 refusal fallback（`fallbacks: "default"`）。

### 每次雲端調用經過的關卡

| 關卡 | 做什麼 | 不通過時 |
|---|---|---|
| 網路預檢（啟動時、每 10 分鐘、網路切換時） | DNS、TCP、TLS 憑證、服務商狀態頁、API 授權（用不花 token 的模型列表接口） | 該服務停用，退回純本地 |
| 地區策略 | 以你申報的**實際所在地**為準；網路出口地區只用來額外停用，不能用來啟用 | 雲端停用 |
| 隱私守衛 | 私鑰、憑證檔內容直接攔截；API Key、Token、密碼、身分證號、手機號、Email、銀行卡號、本機使用者名稱、私密路徑全部遮罩 | 攔截或遮罩 |
| 你的確認 | 對話裏彈出卡片，顯示遮罩後**實際要發送的內容**：允許一次 / 本會話都允許 / 拒絕 | 不發送 |
| 熔斷 / 限流 | 401 停用直到換金鑰；403 立即停用、需手動重置；429 遵循 Retry-After；5xx 最多退避重試 2 次，連續失敗熔斷 5 分鐘；網路超時切回本地；每分鐘 / 每天調用上限 | 返回「請自己處理」 |
| 稽核日誌 | `data/logs/cloud-audit.jsonl`：時間、服務商、模型、字數、遮罩項、結果（不記內容） | — |

輸入框下方的 **「僅本地」** 開關可以讓某個會話完全不碰雲端。

**關於地區**：地區策略是為了遵守服務商的使用條款，不是為了繞過它。如果你實際所在的地區不在服務商支援範圍內，雲端會一直停用，系統就以純本地模式運行。預設的不支援清單只是常見的幾個，請以服務商官方的支援地區頁面為準，可以在 `config.json → security.unsupported_regions` 裏按服務商修改。

## 硬體溫度守護（Thermal Guardian）

| 感測器 | 預設警戒值 | 來源 |
|---|---|---|
| GPU | 85°C | NVIDIA：nvidia-smi（免權限）；AMD / Intel：HorizonSensors |
| CPU | 90°C | LibreHardwareMonitor 運行中，或 HWiNFO CSV 日誌 |
| 記憶體 | 75°C | 同上 |
| SSD | 70°C | 同上 |

CPU / 記憶體 / SSD 溫度需要管理員權限，所以每次啟動時，啟動器會以管理員身分拉起一個很小的 **HorizonSensors.exe**（會彈一次 UAC）：
- 只有它是管理員權限；Edge、Python harness、llama-server 都維持普通權限；
- 它用 [LibreHardwareMonitorLib](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)（MPL-2.0，固定用 0.9.6 的 .NET Framework 構建；**不隨本專案分發**：安裝程式或右欄「硬體溫度」的格子會從它的官方 GitHub Release 下載、按 GitHub 的 SHA256 校驗後放到 `runtime\LibreHardwareMonitor-0.9.6`；也可以用 `launcher\lhm.txt` 指定自己的目錄）每 2 秒把溫度寫到 `data/thermal-lhm.json`；啟動器退出時它也自動結束；
- 會排除「Warning / Critical Temperature」這類門檻值，只取實際讀數；
- **SSD、GPU 有管理員權限就能讀；CPU、記憶體還需要 PawnIO 驅動**（LibreHardwareMonitor 使用的簽名驅動）。本專案不分發它，也不會自動安裝驅動：點右欄寫著「需 PawnIO 驅動」的格子會打開它的[官方發佈頁](https://github.com/namazso/PawnIO.Setup/releases)，下載安裝後重新打開 Horizon 即可；
- 在 UAC 裏選「否」也沒關係，只是這幾項溫度讀不到。

另外也支援 LibreHardwareMonitor 圖形版（WMI）和 HWiNFO 的 CSV 日誌（`config.json → thermal.hwinfo_csv`）作為備用來源。

- 連續 2 次採樣超過警戒值：在兩次推理之間暫停，先自動保存任務狀態，等降到警戒值 -5°C 以下再繼續；
- GPU 超過警戒值 +8°C：立即中止目前這一步，降溫後重做這一步；
- 生成時每 3 秒採樣一次，閒置時每 15 秒一次；右欄「硬體溫度」即時顯示。

## 介面細節

- **引用**：在對話裏選取文字，會浮出「引用 / 複製」工具條（右鍵也會出現）。引用的內容會以引用塊附在下一條消息前面；
- 已關閉瀏覽器的右鍵選單（重新整理、檢視原始碼）和長按拖動圖片 / 圖示；輸入框裏仍然保留系統的剪下 / 貼上選單；
- 程式圖示由 Codex 繪製（`launcher/icon-codex/`）：地平線下的四層地層代表 L1–L4。
- 工作列圖示：Horizon 有自己的 Windows 應用 ID（`HorizonAgents.Desktop`）。啟動器會給桌面和開始選單的捷徑標上這個 ID，並持續把 Edge 應用視窗標成同一個 ID、直接設定 ICO 裏的高解析度圖示，所以工作列不再用 Edge 從 favicon 縮放出來的模糊圖示。

## 四級記憶

| 層級 | 存放位置 | 內容 | 怎麼進出 L1 |
|---|---|---|---|
| **L1** 活躍工作記憶 | GPU KV Cache | 系統規則、鎖定記憶、計劃、階段摘要、最近幾輪對話 | Harness 每一步重新組裝，受「L1 預算」硬性限制 |
| **L2** 專案記憶 | SQLite | 歸檔的對話原文、階段摘要、超長工具輸出、任務狀態 | 自動壓縮寫入；模型用 `memory_search` / `memory_read` 取回 |
| **L3** 長期記憶 | SQLite（+ 可選向量） | 跨專案的經驗、決策、事實、偏好 | 模型用 `memory_write` 寫入；每次提問自動召回相關條目 |
| **L4** 原始資料 | 磁碟 | 程式碼、論文、文件、圖片 | `fs_list` / `fs_read` / `fs_search` / `view_image` |

L2 按「專案」劃分：同一專案下的會話共享 L2。在標題選單 →「移到專案…」可以調整。

### 預算怎麼執行（不靠模型自覺）

每一步調用模型之前，Harness 都會檢查一次：
1. 單次工具輸出超過 `tool_result_max`（6000）時，只把開頭放進 L1，全文存入 L2，並告訴模型用 `memory_read` 分頁讀；
2. 對話歷史超過歷史預算的 85% 時，先把舊的大段工具輸出換成存根；還不夠，再把最舊的若干輪壓縮成「階段摘要」，壓到預算的 50%，原文進 L2；
3. 階段摘要總量超過 `summary_max` 時，把舊摘要合併成一份；
4. 自動召回只使用剩餘空間，不會擠掉對話歷史；
5. 舊圖片在 `keep_images_turns` 輪之後移出 L1，每張圖可省約 1000 tokens。

### 為了 KV 快取命中而設計的佈局

```
[系統規則][工具定義][鎖定區][階段摘要][對話歷史……][自動召回][最新提問]
 └────── 幾乎不變 ─────┘ └ 壓縮時才變 ┘ └─ 只追加 ─┘ └─ 每輪臨時 ─┘
```
前面的部分越穩定，llama.cpp 能複用的前綴就越長，每輪需要重新預填的只有新增的那一小段。

## 給模型的工具

`memory_search` `memory_read` `memory_write` `memory_compact` `memory_pin` `memory_evict` `state_save` `state_restore`
`update_plan`（介面上會顯示計劃卡片）`exit_plan_mode`（規劃模式下提交計劃）、`fs_list` `fs_read` `fs_search` `fs_write` `fs_edit` `view_image` `doc_read` `doc_digest`、
`run_command` `run_python` `job_status` `job_stop`（本機執行）、`web_fetch` `web_search`（上網）、`ask_cloud` `codex_create`（只在有雲端服務通過預檢時出現），以及 `plugins/` 裏的外掛工具

- 檔案工具只能存取 `config.json → workspace.roots` 內的路徑。`fs_write` / `fs_edit` 改檔前，會把舊檔備份到 `data/backups/`。
- `fs_edit` 只替換指定的一段（必須一字不差、只出現一次），保留原檔的編碼和換行風格；介面上顯示 +/− 行數和差異。
- `state_save(kv_cache=true)` 會調用 llama-server 的 slot save，把 KV 快取存到 `data/slots/`。

## 介面

- **左欄**：按專案分組的會話列表；
- **中間**：思考過程（可展開）、工具調用行（綠點成功、紅點失敗，點開可看參數和結果）、計劃卡片、壓縮通知、每輪的速度統計（生成 t/s、預填、快取命中、MTP 接受率）；
- **右欄**：環境狀態、本輪上下文組成（各部分佔多少 token）、L1–L4 用量、記憶列表（可鎖定、刪除、新增）；
- **輸入框下方**：權限模式（手動 / 全自動 / 規劃）、思考強度（極高 / 高 / 低 / 關）和 L1 預算（32K / 64K / 128K / 256K）；
- **右上角 🐞 調試**：每一步實際發給模型的 messages、參數、計時，還能「渲染完整 Prompt」，查看套用 chat template 之後的原文；
- 圖片可以貼上、拖入，或用 ＋ 選取；其他文件（PDF、Word、Excel、PPT、txt…）也一樣，會上傳到 `data/uploads/`，模型用 `doc_read` 讀。

## 讀文件（doc_read）

| 格式 | 怎麼讀 |
|---|---|
| .pdf | pymupdf，每頁一段；沒有文字層的頁（掃描件）會標出來 |
| .docx | python-docx，保留標題層級、清單、表格（按原文順序） |
| .xlsx .xlsm .csv | openpyxl，每個工作表一張 Markdown 表格，帶列號和欄字母（方便說「B7」）；公式取 Excel 保存的計算值，程式生成、沒算過的會顯示公式 |
| .pptx | python-pptx，每張投影片：標題、文字、表格、圖表數據、講者備註 |
| .doc .rtf .odt / .xls .ods / .ppt .odp | 用本機 Office（COM，背景執行、不顯示視窗）轉成新格式再讀；有密碼保護的檔案會直接報錯，不會卡在密碼框 |
| .txt .md 及程式碼 | 自動判斷編碼（UTF-8 / UTF-16 / GB18030 / Big5），`fs_read` 也改用這套判斷 |

- 長文件分段給：每次約 6000 tokens，用 `pages`（"3"、"2-5"、工作表名稱）跳頁，或按提示用 `start_line` 接著讀；
- `as_images=true`：把指定頁（最多 4 頁）轉成圖片交給視覺模組，用來看掃描件、圖表、版面。Word / Excel / PPT 會先用 Office 轉 PDF；
- 解析結果和轉換檔快取在 `data/doc-cache/`（檔案改動後自動失效），可以隨時刪除。

## 長文閱讀模式（doc_digest）

整部小說、長報告這類放不進 L1 的文件，不要讓模型用 `fs_read` 一段段讀進主對話（會塞滿上下文、觸發壓縮，而且非常慢）。
`doc_digest` 在背景用輔助槽位分段讀完：

1. 抽取全文（txt / PDF / Word / Excel / PPT 都可以），按段落切成約 1.6 萬 tokens 一段；
2. 每段調用一次模型（不思考）：輸入 = 之前各段的筆記 + 這一段原文，輸出 = 這一段的筆記（情節、人物、主題寫法、引文、問題）。
   筆記只追加，前綴每次都能命中 KV 快取，只需預填新的原文；
3. 全部讀完後整合成一份全書概覽交回主對話；完整分段筆記存在 `data/workspace/notes/閱讀筆記-*.md`。

主對話只多了幾千 tokens 的概覽。進度會即時顯示在進度行；按停止或「立即傳送」補充會在段與段之間中斷，
進度保存在 `data/doc-cache/digest-*.json`，用同樣參數再調用就從斷點繼續。
讀到 3 萬字以上的檔案時，`fs_read` / `doc_read` 會提示模型改用它。

### 為什麼之前讀小說很慢（2026-12-05 分析，已修正）

| 問題 | 實測影響 | 修正 |
|---|---|---|
| 自動召回每一步重新搜尋，插在本輪提問前；超長工具輸出存進 L2 後召回結果變了，後面整段 KV 快取失效 | 7 次重新預填 4–10 萬 tokens，共 452 秒 | 召回在一輪內固定；不再召回工具輸出原文 |
| 思考失控：一步想了 397 秒寫滿輸出上限，沒有任何產出 | 402 秒 | 超過 `think_cap_tokens` 就中止，附提示重做 |
| 單輪 24 步上限 | 要一直回「繼續」 | 提高到 150 |
| 把整本書讀進主對話 | 上下文 21 萬 / 26 萬，還沒讀完上半部 | `doc_digest` |

## 任務進行中補充

模型運行時輸入框照常可用：
- **Enter / 發送鍵**：補充排隊，顯示在進度行下方（虛線氣泡）。模型下一步開始前（通常是工具執行完之後）插入對話，標為「任務進行中的補充」；模型本來要結束時如果有補充，會接著做；
- **立即傳送**（排隊氣泡上的按鈕，或輸入時按 **Ctrl+Enter**）：馬上中止模型正在生成的這一步，丟棄半截輸出，帶上補充重做；同一批裏還沒開始執行的工具會跳過，讓模型看完補充再決定。標為「優先補充」；
- 排隊氣泡上的 ✎ 取回輸入框修改、× 取消；
- 任務被停止或達到步數上限時，還沒插入的補充會放回輸入框，不會丟；
- 補充插在對話末尾，自動召回仍錨定在原問題前，所以 KV 快取照常命中（實測插入後只需預填約 200 tokens）。

## 權限模式：手動 / 全自動 / 規劃

輸入框下方的 **「權限」** 選單（或在輸入框裏按 **Shift+Tab** 輪流切換），每個會話各自記住，任務進行中也可以切：

| 模式 | 行為 |
|---|---|
| **手動**（預設） | 照下面各節的規則：執行命令、上網、請教雲端、外掛、操作視窗前彈卡片確認 |
| **全自動** | 不再彈確認卡片，Qwen 直接動手、自主做完（Harness 也會提示它別停下來徵求同意）。**攔截清單照樣生效**：格式化、關機、改登錄檔這類不可挽回的操作仍一律擋下；「僅本地」照樣不碰雲端；雲端內容照樣先遮罩。任務中途切到全自動，正在等的確認卡片會一併放行 |
| **規劃** | 先探索、再提計劃：只能讀檔、搜尋、讀文件、上網查資料、跑唯讀命令（`ls`、`Get-Content`、`git status/diff/log`），筆記可以寫在 Qwen 自己的工作區；改檔、執行程式、操作視窗、外掛都會被擋下。查清楚後 Qwen 用 `exit_plan_mode` 提交計劃，你可以選 **批准 · 全自動執行**、**批准 · 手動確認**，或寫意見讓它 **繼續規劃** |

- 模式說明附在對話末尾而不是系統提示裏，切換模式不會讓整段 KV 快取失效；
- 新對話預設「手動」，可以在發第一條消息之前先選好。

## 本機執行（run_command / run_python）

Qwen 可以自己跑程式、看報錯、再修改。用 **Python 3.12 專用虛擬環境** `data/pyenv`（第一次用時由 `exec.python` 指定的直譯器自動建立，不用下載），命令裏的 `python` / `pip` 都指向它，不影響你其他的 Python。

| 權限 | 例子 |
|---|---|
| 直接放行 | `python`、`ffmpeg` / `ffprobe`、`manim`、列目錄、看檔案、`git status/diff/log` |
| 彈確認卡片（可選「本會話都允許」） | 其他命令；以及不管開頭是什麼，只要有 `pip install`、下載（curl / iwr）、`git push` / `reset --hard` |
| 一律攔截 | 格式化、關機、改登錄檔、遞迴刪除磁碟根目錄、關防火牆、下載後直接執行 |

- `exec.mode`：`allowlist`（預設）/ `confirm_all`（每條都確認）/ `auto`（除攔截清單外都放行）；
- 放行清單是為了「不用一直點確認」，**不是沙盒**：Python 腳本本身能做任何事；
- 前景執行預設超時 120 秒（最多 1800）；渲染影片這類長任務用 `background=true`，之後 `job_status` 看進度、`job_stop` 中止；
- 停止 / 立即傳送會連同子進程一起終止；每條命令記錄在 `data/logs/exec-audit.jsonl`。

## 外掛工具（plugins/）

在 `plugins/` 放一個 `.py` 檔就多一個工具，改了自動重新載入。寫法和機械臂範例見 [plugins/README.md](plugins/README.md)。
接真實設備時，安全限制（範圍、速度、急停）寫在外掛的程式碼裏，不靠模型自覺。

## 操作電腦：三層，盡量不碰你的滑鼠（browser / computer，預設關閉）

在 `config.json` 設 `"browser": {"enabled": true}`、`"computer": {"enabled": true}` 打開。Qwen 按這個順序選：

1. **它自己的瀏覽器（`browser`）**：獨立的 Edge 視窗和設定檔（`data/own-browser/`，和你的瀏覽器、帳號分開）。
   點擊、打字經 DevTools 直接送進網頁，**不動你的滑鼠鍵盤**，視窗被擋住也照常工作。`read` 列出頁面上的按鈕 / 連結 / 輸入框並編號，
   點擊用編號最準；畫布、網頁遊戲用 0–1000 相對座標。打開公開網址前會請你確認。`"headless": true` 可以不顯示視窗。
2. **後台操作桌面程式（`computer`，預設 `mouse="background"`）**：把點擊、按鍵、文字訊息直接投遞給目標視窗，用 PrintWindow 截圖，
   **游標不動、視窗不用在最前面**。普通 Windows 程式（WinForms、Win32 控件）大多可以；tkinter、很多遊戲讀的是真實按鍵狀態，對後台訊息沒反應。
3. **借用你的滑鼠鍵盤（`mouse="real"`）**：只在後台沒反應時用。借之前**彈出 Windows 視窗**說明要操作哪個視窗、為什麼，你按「是」才借
   （60 秒不回應算不同意）。你一動滑鼠就立即停下；用完、閒置 45 秒、要等很久、或這一輪結束都會自動歸還——**游標放回原位、原來的視窗叫回前面，
   再彈一個通知**告訴你借了多久、做了幾個操作。滑鼠移到螢幕左上角是緊急停止。

其他：
- **座標**：預設 0–1000 相對座標。實測 Qwen4-35B-A3B 看圖定位 6/6 命中，誤差 0–3 像素；但它自己用格距推算的位置會錯一整行，
  所以工具說明要求「從截圖上直接讀、對準提示標記」，結果裏也不再寫截圖的像素大小。`points` 一次送出多個點擊（先點棋子再點目的地），省一輪推理。
- **安全**：只能操作選中的那個視窗；Horizon 自己的介面、Claude、UAC / 登入畫面不能選。截圖只保留最近 3 張（`keep_screens`）。
  操作記錄在 `data/logs/computer.log`。不支援高 DPI 的舊程式會自動換算座標。
- **遊戲**：按鍵用掃描碼送出，`hold_ms` 按住、`look` 轉視角（都需要借用真滑鼠）。以系統管理員身份執行的遊戲需要 Horizon 也以系統管理員身份啟動。
  很多網路遊戲的條款禁止自動化操作，可能封號。

測試用應用：`testapps/xiangqi.html`（網頁版，給 `browser`；`?mode=engine` 黑方電腦走）和 `testapps/xiangqi.py`
（tkinter 桌面版，給 `computer`；`--mode duo` 雙人、`--mode qwen` 和本地 Qwen 下、`--state s.json` 輸出局面），規則和引擎移植自 Manim 創作工作站。

### 適配層和經驗積纍（以象棋為例：`plugins/xiangqi_board.py`）

看圖、點擊、判斷規則都交給代碼，模型只做選擇。這是讓本地模型的 computer use 又快又不出錯的做法：

- **看**：開局時校準一次（棋盤原點、格距、每種棋子的字形樣本），之後每張截圖 0.08 秒認出整個局面，不經過模型；
- **規則**：獨立實現的走法生成（含將軍、將帥對臉、困斃判負），和測試台的引擎在 43,679 個局面上逐一核對一致；
- **做**：模型從編號的合法走法清單裏選一步，代碼換算成點擊、核對結果、等對手走完。選不到不合法的棋。

清單上每一步帶三路證據（仿 SO-101 的 GOOD / BASELINE / BAD）：代碼算的安全提示（⚠⚠ 走完會被一步將死、⚠ 會被白吃、
吃子、將軍、化解威脅），以及過去的經驗（★ / ✗ 完全相同的局面、≈★ / ≈✗ 相似局面）。熟練走法（≥3 局、平均結果 ≥0.7、
從沒丟過子）由代碼直接走，不調模型。經驗按四層記憶存放：

| 層 | 放在哪 | 內容 |
|---|---|---|
| L1 | 上下文 | 文字棋盤 + 帶提示的走法清單 |
| L2 | 記憶體，隨這一局 | 正在下的這一局：走過的步、每步得失、丟過的子；結果確定後才畢業進 L3 |
| L3 | 記憶體索引（RAG，`xiangqi.l3_mb` 上限，預設 64 MB） | 精煉經驗：精確局面表 + 局部特徵的相似檢索；重啟時從 L4 重建 |
| L4 | SSD：`data/xiangqi_memory.db` | 每一局、每一步、對手回應、得失、教訓；模型用 `history` / `experience` 按需讀 |

得失由代碼客觀判斷（對手回應後、算上紅方能立刻吃回的部分），不信模型自己說。這些記錄也可以直接當後訓練數據。

無界面訓練（不截圖、不佔滑鼠，和同一個電腦引擎對下，經驗寫進同一個經驗庫）：

```powershell
python testapps\xiangqi_train.py --condition experience --games 30
python testapps\xiangqi_train.py --report
```

`--condition baseline` / `safety` 是對照組（不讀寫經驗），用來分開量「安全提示」和「經驗」各自的作用。
`--condition engine` 再加上參謀引擎（`plugins/xiangqi_lib/search.py`）：每步標「引擎 +x」，往後看 `--engine-depth` 步
（預設 3，多核並行）。界面對局裏用 `xiangqi.engine_depth` 設定（預設 2，0 = 不用）。

對電腦引擎（engine-d2）的結果：

| 組 | 局數 | 勝 | 負 | 未完 |
|---|---|---|---|---|
| safety | 20 | 9 | 5 | 6 |
| experience | 200 | 100 | 46 | 54 |
| engine | 60 | 56 | 2 | 2 |

自己和它下：

```powershell
python testapps\xiangqi.py --mode qwen
```

Qwen 執紅先走，你執黑（棋盤翻轉，你在下方），每步 1–2 秒，不截圖、不動滑鼠；「Qwen 用參謀引擎」可以隨時開關。
和你下的棋會記進經驗庫，對手畫像記在「human」名下；悔棋以後那一局不再記錄。

## 上網（web_fetch / web_search）

仿 Claude 的兩步：`web_search` 只回傳結果清單；`web_fetch` 讀具體網頁，頁面很長時用本地 Qwen（輔助槽位）只摘出和 prompt 相關的部分，全文存到工作區 `scratch/web/`。

- 讀網頁不經過任何雲端，Harness 直接連目標網站（走系統代理）；本機、內網地址一律拒絕；每次請求前彈確認卡片；
- 搜尋服務：點右欄「雲端協作」裏的 DeepSeek 那一行（或「設定」），在「網路搜尋」裏填金鑰，用 Windows DPAPI 加密保存，存好下一條消息就能用：
  - **DeepSeek**：官方搜尋 API（`/v1/tools/search`），和 DeepSeek 模型用同一把 API Key，按成功請求計費（約 5 元 / 1000 次），結果帶 600–800 字的長摘要；預設排第一；
  - **百度**：千帆平台的官方「百度搜索」API，需要 API Key，中文內容最好；
  - **Brave**：Brave Search API，需要 API Key；
  - **Codex**：用 ChatGPT 訂閱的官方 web_search，不需要金鑰，每次約 20–30 秒，經過和 `ask_cloud` 一樣的關卡；
- `web_search(site="zhihu.com")` 限定站內搜尋。知乎拒絕程式直接讀頁面（403），所以知乎內容以搜尋結果的摘要為主；不會繞過網站的反爬或人機驗證；
- 「僅本地」會話不提供上網工具。

## 輸出內容（右欄）

列出這個會話裏 Qwen 建立 / 修改過的檔案（含 Codex 產出），正在寫的標「編輯中」。點擊預覽：程式碼直接顯示，圖片 / 影片直接看，
HTML 在沙盒 iframe 裏實際運行（不同源，碰不到 Horizon 的 API），可切換原始碼、重新載入、在新視窗打開。

## 測試與版本庫

```powershell
python -m unittest discover -s tests -v     # 離線測試，幾秒，不需要模型
python tests\live_test.py                   # 實機測試，會開模型，約 5 分鐘；先退出正在運行的 Horizon
```

兩者都用臨時資料目錄，不碰你的會話和設定。專案是 git 倉庫：`data/`（資料庫、記憶、金鑰、日誌）和編譯出的 `.exe` 不進版本庫。

## 主要設定（config.json）

| 鍵 | 預設 | 說明 |
|---|---|---|
| `runtime.ctx_size` | 按顯存推算 | 服務端窗口：顯存 12GB 以上 256K、8GB 128K、更少或純 CPU 64K。只有 1/4 的層是全注意力，KV 用 q8_0（每 token 約 13.33 KiB）。輸入框下方的「上下文」選單可以隨時切換，見上方「上下文方案」 |
| `runtime.batch_size` / `ubatch_size` | 2048 / 2048 | ubatch 越大預填越快，但計算緩衝會佔更多顯存 |
| `runtime.threads` | 0（自動） | CPU 線程數；0 = 混合架構取 P 核 + E 核 / 4，其他取物理核心數（最多 16），見上方實測 |
| `runtime.device` | 空（自動） | 有多個裝置時指定 llama-server 用哪個（`CUDA0`、`Vulkan1`…，見 `llama-server --list-devices`）；設定頁會自動選主顯卡 |
| `runtime.cache_ram` | 0（自動） | 提示快取上限（MiB），0 = 按上下文推算剛好放得下一份滿上下文的對話（256K 約 5.4GB），記憶體不夠時自動縮小 |
| `runtime.vision_mode` | on_demand | `on_demand` 按需載入 / `always` 常駐 |
| `runtime.vision_idle_minutes` | 10 | 視覺模組閒置多久後卸載 |
| `runtime.use_mtp` / `spec_draft_n_max` | false / 2 | MTP 推測解碼，實測在這台機器上不划算 |
| `runtime.image_min_tokens` / `image_max_tokens` | 1024 / 1024 | Qwen-VL 系列建議圖片至少 1024 tokens |
| `runtime.extra_args` | [] | 追加的 llama-server 參數，例如 `--n-cpu-moe 20`。寫了 `--cache-ram` 就以它為準，不再用 `runtime.cache_ram` |
| `budget.l1_tokens` | 65536 | 每步實際送進模型的上限。越小預填越快，壓縮越頻繁 |
| `budget.reserve_output` | 16384 | 輸出預留（含思考），每步思考 + 回答不能超過它，也從 L1 預算裏扣除；最多取 L1 預算的 1/4。極高強度另見 `generation.effort_profiles` |
| `generation.reasoning_effort` | high | xhigh / high / low / off（Qwen4 模板原生支援） |
| `generation.max_steps` | 150 | 單輪最多幾步（每步 = 一次模型調用），到了會暫停，回覆「繼續」接著做 |
| `generation.think_cap_tokens` | 10000 | 一步裏思考超過這麼多 tokens 還沒有任何回答 / 工具調用，就中止重做（0 = 不限制） |
| `generation.preserve_thinking` | true | 保留歷史思考（Qwen4 模板的預設）。對話只往後追加，新一輪開頭不用重算上一輪：實測一輪 7.6K tokens 的任務後，下一輪開頭預填從 7,658 降到 38 tokens。代價是思考留在上下文裏 |
| `generation.effort_profiles` | xhigh：30000 / 32768 | 按思考強度單獨設定 `think_cap_tokens` 和 `reserve_output`。極高要想得久，用 1 萬的思考上限會被誤判成失控；沒列出的強度用全局值。輸出預留仍受「L1 預算的 1/4」封頂：L1 設 128K 以上才拿得到完整的 32768（64K 時是 16384） |
| `embedding.enabled` | false | 設為 true 後，用本機 EmbeddingGemma 2（CPU）給 L2/L3 建向量索引，和全文檢索混合排序 |

顯存和記憶體的分配交給 llama-server 的 `--fit` 自動處理：16GB 顯存放不下的 MoE 專家權重會留在 RAM。
如果載入失敗或速度不理想，查看日誌，再用 `extra_args` 手動指定 `--n-cpu-moe N`。

## 目錄

```
Horizon-Agents/
  Horizon.exe            啟動器（系統匣常駐，桌面捷徑指向它；launcher\build.cmd 編譯）
  啟動.cmd               備用啟動方式（帶命令行視窗）
  launcher/              啟動器（Horizon.cs、AppIdentity.cs）、溫度感測器（HorizonSensors.cs）、圖示、編譯腳本
  installer/             安裝程式（Setup.cs）和打包腳本 build.cmd
  config.example.json    設定範本；你自己的 config.json 由設定頁 / 安裝程式生成，不進版本庫
  requirements*.txt      可選的 Python 套件（讀文件 / 雲端顧問 / 向量檢索）
  harness/               後端（Python；hardware 硬體偵測，firstrun 首次設定，security/ 安全系統，providers/ 雲端服務商，executor 本機執行，web 上網，plugins 外掛）
  plugins/               外掛工具（examples/ 裏是範例，不會載入）
  tests/                 離線測試和實機測試
  ui/                    前端（無框架、離線）
  runtime/               安裝程式下載的 Python / Node.js / llama.cpp（不進版本庫）
  data/                  資料庫 horizon.db、圖片、KV slot、日誌、備份、pyenv（本機執行用的虛擬環境）、jobs（背景任務輸出）
```

## 致謝

Horizon Agents 是在 **[Claude](https://www.anthropic.com/claude)**（Anthropic）的協助下設計和開發的：
從架構、四級記憶和上下文調度，到硬體適配、安裝程式、模型辨認與下載、測試和文件，都是和 Claude（Claude Code）一起完成的。謝謝 Claude。

也感謝這些開源專案和模型：[llama.cpp / ggml](https://github.com/ggml-org/llama.cpp)、Qwen 團隊的 Qwen4-35B-A3B、
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)，以及 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 裏列出的其他軟體。

## 授權

Copyright (C) 2026 Horizon Agents contributors

Horizon Agents 是自由軟體：你可以按 [GNU 通用公共授權條款第 3 版](LICENSE)（或你選擇的任何更新版本）再分發和修改它。
**分發修改版或衍生作品時，必須同樣以 GPL-3.0 公開完整原始碼，保留版權和授權聲明，並註明你做了哪些修改。**
本程式不提供任何擔保。用到的第三方軟體、模型和服務各有自己的授權，見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

