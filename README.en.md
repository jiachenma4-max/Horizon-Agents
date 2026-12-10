# Horizon Agents

A local agent harness built specifically for **Qwen4-35B-A3B** (Q4_K_M + vision mmproj, optional MTP) on llama.cpp.
It has four-tier memory with virtual context scheduling, local code execution, a hardware thermal guard and a Claude Code-style interface.
The core uses only the Python standard library; reading PDF / Office files and the cloud advisors use optional packages.

[中文說明](README.md) · License: [GPL-3.0](LICENSE) · [Third-party software and licenses](THIRD_PARTY_NOTICES.md)

> **Qwen4-35B-A3B only.** The thinking switch, chat template (`--jinja` with the Qwen4 template's `enable_thinking` / `reasoning_effort`),
> KV-cache and context budgets, and the MTP / vision handling were all measured and tuned for this model.
> Other models will often start, but they are not supported and may not work properly.

```
Browser UI (Claude Code style)
   │  HTTP / SSE
Harness controller (harness/, Python)
   ├─ context scheduler  budget.py     assembles L1 under a hard token budget
   ├─ compaction         compactor.py  old turns → stage summaries, originals to L2
   ├─ tools              tools.py      memory, plan, files, documents, images, exec, web
   ├─ agent loop         agent.py
   └─ storage            store.py      SQLite + FTS5 trigram (CJK search works)
   │  local HTTP (127.0.0.1:8080)
llama-server.exe (official llama.cpp build matched to your GPU, started by the harness)
   │
Qwen4-35B-A3B GGUF weights (+ on-demand vision mmproj, optional MTP)
```

## Hardware support

| Category | Supported | Inference backend (picked automatically) |
|---|---|---|
| NVIDIA GPUs | GeForce / RTX / workstation cards | CUDA (CUDA 12 or 13 build chosen from the driver version), Vulkan as fallback |
| AMD GPUs | Radeon discrete, Ryzen integrated (780M / 890M / Strix Halo, …) | Vulkan, HIP (ROCm) as an option |
| Intel GPUs | Arc discrete (A / B series), Arc integrated (Core Ultra) | Vulkan, SYCL as an option; older UHD / Iris Xe falls back to CPU |
| Intel CPUs | including P-core / E-core hybrids (12th gen and later, Core Ultra) | threads = P-cores + E-cores / 4 |
| AMD CPUs | Ryzen / Threadripper | threads = physical cores (max 16) |
| ARM64 CPUs | NVIDIA, Qualcomm Snapdragon | ARM64 GPU builds when available (CUDA / Vulkan / Adreno OpenCL), otherwise CPU |

**Memory**: the weights are about 33GB. MoE expert weights that don't fit in VRAM stay in system RAM (llama-server's `--fit`) and run on the CPU,
so you need **VRAM + RAM of at least 48GB** (for example 16GB VRAM + 32GB RAM). The context length is sized from VRAM:
256K with 12GB or more, 128K with 8GB, 64K below that or CPU-only.

Windows 10 / 11 only (the launcher, installer, DPAPI key storage and sensors are Windows-specific).

## Install

**Installer (recommended)** — download `HorizonAgents-Setup.exe` from Releases:

1. Choose the install folder (defaults to your user folder; no admin rights needed) and your region (Mainland China switches downloads to domestic mirrors).
2. Setup looks for an existing **Python 3.10+** and **Node.js 18+** and uses them; if missing, it downloads the official builds
   (for Horizon only — your system PATH is not changed). It then downloads the official **llama.cpp** build for your GPU and the **LibreHardwareMonitor** sensor library, and sizes the settings for your hardware.
3. On first start, Horizon shows a "Hardware & model setup" page. It finds a Qwen4-35B-A3B already on your PC, or downloads it right there (see *Model* below).

Setup follows your Windows display language — Traditional Chinese, Simplified Chinese or English (switch on the welcome page, or run `HorizonAgents-Setup.exe /lang=en`) — and makes the same language Horizon's default UI language; you can change it any time in the right panel.

Every download is verified: the Python installer's Authenticode signature (Python Software Foundation), Node.js against the official SHASUMS256.txt,
and llama.cpp against the SHA256 that GitHub publishes for each release asset.

## Model

Horizon supports **Qwen4-35B-A3B** only. The recommended files are **Q4_K** (three parts, about 30.7GB) plus the **mmproj Q8_0** vision
projector (0.6GB) from the llama.cpp organisation's [`ggml-org/Qwen4-35B-A3B-GGUF`](https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF);
the MTP draft model is optional. All of Horizon's settings were measured with these files.

**Detection**: the setup page looks in the usual places (Downloads, `models\`, LM Studio / Hugging Face / ModelScope caches, Ollama)
and three levels deep on every fixed drive, and **reads the GGUF header** (model name, architecture, expert counts) to recognise
Qwen4-35B-A3B even if the file was renamed. An mmproj and MTP file in the same folder are confirmed by header and picked up too.

**Download it in the app** (setup page → *Download the model*):

- Source: Hugging Face or ModelScope — the same `ggml-org` repo on both; Mainland China defaults to ModelScope.
- Quant: chosen from your VRAM + RAM. Q4_K if it fits; otherwise a smaller quant, with a note that it isn't the tuned one.
- It lists the files, the total size and the free disk space first, and won't start if the disk is too small.
- **Resumable**: network drops are retried; pause or quit and it continues where it stopped.
- **Every file is SHA256-checked** against the repo's hashes; a bad file is deleted and fetched again. The model is selected automatically when done.
- *Find other repos* offers well-known quantizers (unsloth, bartowski, lmstudio-community); uncensored / distilled / merged variants are labelled as unofficial.

Command line: `python -m harness setup --download-model` (optionally `--quant Q4_K`, `--source modelscope`); run it again to resume.
Models go to `models\` in the install folder (not tracked by git).

**From source**:

```powershell
git clone <this repo> Horizon-Agents; cd Horizon-Agents
python -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt   # document readers; optional
.venv\Scripts\python -m harness setup --region US        # detect hardware, download llama.cpp for your GPU, write config.json
.venv\Scripts\python -m harness --start-model             # open http://127.0.0.1:8765/ and pick the model on the setup page
```

`python -m harness hardware` prints the detected CPU / GPU / RAM and the recommended settings.
Your settings live in `config.json` (not tracked by git); `config.example.json` is the template.
To build the launcher and the installer yourself: `launcher\build.cmd` and `installer\build.cmd` (both use the .NET Framework compiler that ships with Windows).

## Using it

- Double-click **Horizon Agents** on the desktop or in the Start menu. The harness and llama-server start in the background, and the UI opens as an Edge app window.
  A tray icon stays in the notification area: double-click to reopen the window; right-click → *Quit* stops the model and frees VRAM and RAM.
- Every chat is bound to a **working folder**, like Claude Code. A `HORIZON.md` (or `AGENTS.md`) in that folder is added to the system prompt.
- The interface language can be switched between Traditional Chinese, Simplified Chinese and English (right panel).

## Main features

- **Four-tier memory**: L1 working context under a hard token budget; L2 project memory (archived turns, summaries, large tool outputs);
  L3 long-term memory across projects (Markdown files with a `MEMORY.md` index); L4 files on disk.
  Old turns are compacted into stage summaries automatically; the model pulls details back with `memory_search` / `memory_read`.
- **Prompt-cache friendly layout**: stable parts (system prompt, tool definitions) come first, so llama.cpp's prefix cache hits across turns and chats.
- **Tools**: memory, plans, file read / write / edit, document reading (PDF, Word, Excel, PowerPoint), long-document digest, image viewing,
  local execution (`run_command` / `run_python` with an allowlist and confirmations), headless browser checks, web fetch / search, plugins.
- **Permission modes** (per chat; the "Permissions" menu under the input box, or **Shift+Tab**): **Ask** (default) asks before commands,
  web access, cloud calls, plugins and window control; **Auto** runs without asking (the block list for irreversible operations such as
  formatting or shutdown still applies); **Plan** is read-only exploration that ends with an `exit_plan_mode` plan you approve
  (then continue in Auto or Ask) or send back with feedback.
- **Cloud advisors (optional)**: Claude, GPT or Codex can be consulted when the local model is unsure — behind a network preflight, region policy,
  privacy masking, your confirmation, a circuit breaker and an audit log. Without them, everything runs locally.
- **Thermal guard**: GPU / CPU / RAM / SSD temperatures; pauses between inference steps when a limit is exceeded, and aborts the current step if the GPU runs far too hot.
  NVIDIA GPU temperatures come from `nvidia-smi`; CPU, AMD / Intel GPU, RAM and SSD temperatures use LibreHardwareMonitor 0.9.6, which setup (or a click on the temperature panel) downloads from its official GitHub release and checks against GitHub's SHA256. CPU and RAM readings also need the PawnIO driver, which you install yourself from its [official releases](https://github.com/namazso/PawnIO.Setup/releases); the panel links there.

## Main settings (`config.json`)

| Key | Default | Meaning |
|---|---|---|
| `runtime.ctx_size` | from VRAM | server context window (256K / 128K / 64K, see above). The **Context** menu under the input box switches it at any time (restarts the model, about 20 s): a shorter context leaves more expert weights in VRAM, so generation is faster — on an RTX 5080 Laptop 16GB about 54 t/s at 256K, 61 at 192K, 65 at 128K |
| `runtime.ubatch_size` | 2048 | larger is faster prefill but a bigger compute buffer; the menu's "small batch" option halves it (slightly faster generation, slower prefill) |
| `runtime.threads` | 0 (auto) | CPU threads; auto = P + E/4 on hybrids, physical cores otherwise (max 16) |
| `runtime.device` | empty (auto) | which device llama-server uses when there are several (`CUDA0`, `Vulkan1`, … from `llama-server --list-devices`) |
| `runtime.cache_ram` | 0 (auto) | prompt-cache limit in MiB; auto fits one full-context conversation (about 5.4GB at 256K), smaller when RAM is tight |
| `runtime.vision_mode` | on_demand | load the vision mmproj only when an image arrives, unload after `vision_idle_minutes` |
| `runtime.use_mtp` | false | MTP speculative decoding |
| `runtime.extra_args` | [] | extra llama-server arguments, e.g. `--n-cpu-moe 20`. llama-server suggests `--load-mode none`; measured, it is only 1–3 t/s faster but raises the process's private memory from about 16.6GB to 29GB, so Horizon leaves it off |
| `budget.l1_tokens` | ctx / 2, max 64K | tokens actually sent to the model per step |
| `generation.reasoning_effort` | high | xhigh / high / low / off (native to the Qwen4 template) |
| `security.declared_region` | set at install | your region, used by the cloud-advisor region policy |

## Tests

```powershell
python -m unittest discover -s tests -v     # offline tests, a few seconds, no model needed
python tests\live_test.py                   # live test: starts the model, about 5 minutes; quit Horizon first
```

## Acknowledgments

Horizon Agents was designed and built with the help of **[Claude](https://www.anthropic.com/claude)** by Anthropic.
The architecture, four-tier memory and context scheduling, hardware support, installer, model detection and download, tests and docs
were all worked out together with Claude (Claude Code). Thank you, Claude.

Thanks also to the open-source projects and models this builds on: [llama.cpp / ggml](https://github.com/ggml-org/llama.cpp),
the Qwen team's Qwen4-35B-A3B, [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor),
and everything listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

Copyright (C) 2026 Horizon Agents contributors

Horizon Agents is free software: you can redistribute it and/or modify it under the terms of the [GNU General Public License](LICENSE)
as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
**If you distribute a modified version or a derivative work, you must release its complete source code under the GPL-3.0 as well,
keep the copyright and license notices, and state your changes.**
This program is distributed WITHOUT ANY WARRANTY. Third-party software, models and services have their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
