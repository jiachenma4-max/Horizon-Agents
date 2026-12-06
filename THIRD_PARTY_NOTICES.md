# 第三方軟體與授權 / Third-party software and licenses

Horizon Agents 本身以 **GNU General Public License v3.0（GPL-3.0-or-later）** 發佈，見 [LICENSE](LICENSE)。

本倉庫和安裝程式**不內含**下列任何第三方程式或模型權重。它們由安裝程式或使用者從各自的官方來源下載到使用者自己的電腦上，各自適用自己的授權。下表列出 Horizon Agents 用到或可選用的全部第三方軟體，方便你在分發衍生作品時核對義務。

Horizon Agents itself is released under the **GNU General Public License v3.0 (GPL-3.0-or-later)**; see [LICENSE](LICENSE).

This repository and the installer **do not bundle** any of the third-party programs or model weights below. The installer (or the user) downloads them from their official sources onto the user's own machine, and each keeps its own license. The tables list every third-party component Horizon Agents uses or can optionally use, so you can check your obligations when distributing derivative works.

## 推理與執行環境 / Inference and runtimes

| 軟體 Software | 用途 Purpose | 授權 License | 取得方式 How it is obtained |
|---|---|---|---|
| [llama.cpp / ggml](https://github.com/ggml-org/llama.cpp)（`llama-server.exe`） | 本機推理引擎 / local inference engine | MIT | 安裝程式或設定頁從 GitHub Releases 下載，按 GitHub 提供的 SHA256 校驗 |
| NVIDIA CUDA 執行庫（cudart、cuBLAS，隨 llama.cpp 的 CUDA 構建提供） | NVIDIA GPU 加速 | [NVIDIA CUDA EULA](https://docs.nvidia.com/cuda/eula/)（可再分發元件） | 同上，只在選用 CUDA 構建時下載 |
| AMD HIP / ROCm 執行庫（隨 llama.cpp 的 HIP 構建提供） | AMD GPU 加速（可選） | 見 AMD ROCm 各元件授權 | 同上，只在選用 HIP 構建時下載 |
| Intel oneAPI / SYCL 執行庫（隨 llama.cpp 的 SYCL 構建提供） | Intel GPU 加速（可選） | 見 Intel oneAPI 各元件授權 | 同上，只在選用 SYCL 構建時下載 |
| [Python](https://www.python.org/)（3.10 以上） | 執行 harness | PSF License 2.0 | 優先使用電腦上已有的；沒有時從 python.org（或 npmmirror 鏡像）下載官方安裝檔，驗證 Python Software Foundation 的數位簽章 |
| [Node.js](https://nodejs.org/)（18 以上，可選） | Codex CLI、本機執行 node / npx | MIT（及其內附元件的授權） | 優先使用電腦上已有的；沒有時從 nodejs.org（或 npmmirror 鏡像）下載官方 zip，按官方 SHASUMS256.txt 校驗 |
| Microsoft Edge（系統已安裝的） | 介面的應用模式視窗、`browser_check` 無頭瀏覽器 | Microsoft 軟體授權條款 | Windows 自帶，不分發 |
| .NET Framework 4.x 編譯器 `csc.exe` | 編譯啟動器和安裝程式 | Microsoft 軟體授權條款 | Windows 自帶，不分發 |

`llama-server.exe` 作為獨立進程運行，Horizon 只通過本機 HTTP 與它通訊，沒有連結到它的任何程式庫。

`llama-server.exe` runs as a separate process; Horizon talks to it only over local HTTP and links none of its libraries.

## 模型權重 / Model weights

| 模型 Model | 用途 | 授權 License | 取得方式 |
|---|---|---|---|
| Qwen4-35B-A3B（GGUF，含視覺 mmproj、可選 MTP） | 主模型 / main model | 推薦檔案的 GGUF 中繼資料標示 Apache-2.0；以模型發佈頁（model card）為準 / Apache-2.0 per the GGUF metadata of the recommended files; the model card is authoritative | 使用者在設定頁按下載後，從 Hugging Face 或 ModelScope 的 `ggml-org/Qwen4-35B-A3B-GGUF`（或使用者選的倉庫）下載到自己的電腦，逐檔 SHA256 校驗；Horizon 不分發 |
| EmbeddingGemma（可選） | 本機向量檢索 / local embeddings | Gemma Terms of Use | 使用者自己下載，預設關閉 |

## Python 套件（可選）/ Python packages (optional)

由安裝程式用 pip 從 PyPI（或清華大學鏡像）安裝到 Horizon 自己的虛擬環境 `.venv`。核心功能只用 Python 標準庫。

Installed by the installer with pip from PyPI (or the Tsinghua mirror) into Horizon's own virtual environment `.venv`. The core uses only the Python standard library.

| 套件 Package | 用途 | 授權 License | 對應檔案 |
|---|---|---|---|
| [PyMuPDF](https://github.com/pymupdf/PyMuPDF) | 讀 PDF | **AGPL-3.0**（或 Artifex 商業授權） | requirements.txt |
| [python-docx](https://github.com/python-openxml/python-docx) | 讀 Word | MIT | requirements.txt |
| [openpyxl](https://foss.heptapod.net/openpyxl/openpyxl) | 讀 Excel | MIT | requirements.txt |
| [python-pptx](https://github.com/scanny/python-pptx) | 讀 PowerPoint | MIT | requirements.txt |
| [anthropic](https://github.com/anthropics/anthropic-sdk-python) | Claude 顧問（可選） | MIT | requirements-cloud.txt |
| [openai](https://github.com/openai/openai-python) | GPT 顧問（可選） | Apache-2.0 | requirements-cloud.txt |
| [PyTorch](https://github.com/pytorch/pytorch) | 本機向量檢索（可選） | BSD-3-Clause | requirements-embedding.txt |
| [sentence-transformers](https://github.com/UKPLab/sentence-transformers)（及其依賴 transformers 等） | 本機向量檢索（可選） | Apache-2.0 | requirements-embedding.txt |

**關於 PyMuPDF（AGPL-3.0）**：GPL-3.0 第 13 條允許與 AGPL-3.0 的作品結合。Horizon 不內含 PyMuPDF；如果你分發一個**內含** PyMuPDF 的版本（例如把 `.venv` 一起打包），或讓別人通過網路使用這樣的版本，那部分需要遵守 AGPL-3.0。不想受 AGPL 約束，可以不裝 requirements.txt 裏的 PyMuPDF，PDF 讀取功能會停用，其他功能不受影響。

**About PyMuPDF (AGPL-3.0)**: GPL-3.0 section 13 permits combining with AGPL-3.0 works. Horizon does not bundle PyMuPDF; if you distribute a build that **includes** it (for example, shipping the `.venv`), or let others use such a build over a network, that part is subject to AGPL-3.0. To avoid AGPL terms, skip PyMuPDF; only PDF reading is disabled.

## 硬體溫度 / Hardware temperatures

| 軟體 Software | 用途 | 授權 License | 取得方式 |
|---|---|---|---|
| [LibreHardwareMonitorLib](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)（及其依賴 HidSharp） | `HorizonSensors.exe` 讀 CPU / AMD 與 Intel GPU / 記憶體 / SSD 溫度 | MPL-2.0（HidSharp：Apache-2.0） | 安裝程式或介面從官方 GitHub Release（v0.9.6，`LibreHardwareMonitor.zip`）下載到使用者電腦的 `runtime\LibreHardwareMonitor-0.9.6`，按 GitHub 的 SHA256 校驗，並附上授權與原始碼位置（`SOURCE.txt`）；不隨本專案分發 |
| PawnIO 驅動（LibreHardwareMonitor 讀 CPU / 記憶體溫度用） | 讀 CPU / 記憶體溫度 | 見其官方發佈頁 | 使用者從[官方發佈頁](https://github.com/namazso/PawnIO.Setup/releases)自己安裝；**不放進倉庫或 Release，Horizon 不會自動安裝驅動** |
| `nvidia-smi`（NVIDIA 驅動自帶） | 讀 NVIDIA GPU 溫度和顯存 | NVIDIA 驅動授權 | 隨驅動安裝，不分發 |
| HWiNFO（可選） | 以 CSV 日誌作為溫度來源 | HWiNFO 授權（免費版 / 專業版） | 使用者自己安裝，不分發 |

MPL-2.0 與 GPL-3.0 相容（MPL-2.0 第 3.3 條）。`HorizonSensors.exe` 在編譯時引用 LibreHardwareMonitorLib.dll，執行時從使用者指定的目錄載入，不把它打包進來。

MPL-2.0 is compatible with GPL-3.0 (MPL-2.0 section 3.3). `HorizonSensors.exe` references LibreHardwareMonitorLib.dll at build time and loads it at run time from a folder the user provides; it is not bundled.

## 雲端服務與命令列工具（可選）/ Cloud services and CLIs (optional)

這些是第三方服務，使用時適用各自的服務條款和地區限制；Horizon 不分發它們的任何程式碼。

These are third-party services under their own terms and region restrictions; Horizon distributes none of their code.

| 服務 / 工具 | 用途 | 條款 |
|---|---|---|
| Anthropic Claude API | 雲端顧問 | Anthropic 商業條款 |
| OpenAI API、[Codex CLI](https://github.com/openai/codex)（Apache-2.0） | 雲端顧問、網路搜尋、產出檔案 | OpenAI 條款 |
| DeepSeek 搜尋 API、百度千帆搜尋、Brave Search API | `web_search` | 各自的服務條款 |
| GitHub Releases API | 下載 llama.cpp | GitHub 條款 |
| Hugging Face Hub API、ModelScope（魔搭）API | 搜尋倉庫、列出檔案、下載模型 | 各自的服務條款 |
| npmmirror、清華大學 TUNA PyPI 鏡像 | 中國大陸下載來源 | 各鏡像站的使用條款 |

## 其他 / Other

- `ui/t2s-data.js`：繁簡對照字表，由 Windows 的 `LCMapStringEx` 生成。
- 圖示（`launcher/horizon.*`、`ui/icons/`）由 OpenAI Codex 的圖像生成工具按 `launcher/icon-codex/prompt.txt` 繪製（初稿由 `launcher/make_icon.py` 繪製），作為本專案的一部分隨 GPL-3.0 發佈。
- `ui/t2s-data.js`: a Traditional→Simplified character table generated with Windows `LCMapStringEx`.
- Icons (`launcher/horizon.*`, `ui/icons/`) were drawn with OpenAI Codex's image tool from `launcher/icon-codex/prompt.txt` (first draft by `launcher/make_icon.py`) and are released with this project under GPL-3.0.
