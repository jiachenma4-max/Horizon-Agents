"""實機回歸測試：會啟動模型（約 1 分鐘載入），跑幾個真實場景，最後印出通過 / 失敗清單。約 4–6 分鐘。

    cd Horizon-Agents
    python tests\\live_test.py            # 全部
    python tests\\live_test.py exec web   # 只跑名字裏含這些字的場景

- 用臨時資料目錄（HORIZON_DATA）和另一個端口（8766）跑一個獨立的 Horizon，不碰你的會話、記憶、設定；
- 介面上改設定（思考強度）不會寫回 config.json；
- 需要確認的操作（讀網頁等）由測試自動允許；
- 先關掉正在運行的 Horizon（系統匣右鍵 → 退出），兩個 llama-server 會搶顯存和端口。
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="horizon-live-"))
DATA = TMP / "data"
FOLDER = TMP / "project"
PORT = 8766
H = f"http://127.0.0.1:{PORT}"
PLUGIN = ROOT / "plugins" / "zz_live_test.local.py"

SERVER = r'''
import sys
sys.path.insert(0, {root!r})
from harness import config as C
_load = C.load
def load():
    cfg = _load(); cfg["ui"]["port"] = {port}; cfg["ui"]["open_browser"] = False
    return cfg
C.load = load
C.save = lambda cfg: None
sys.argv += ["--start-model", "--no-browser"]
from harness import server
server.main()
'''

PLUGIN_CODE = '''
def echo(args, ctx):
    return "LIVE-ECHO:" + str(args.get("text", ""))[::-1]
TOOLS = [{"name": "live_echo", "fn": echo, "description": "測試用：把文字反轉後加上前綴返回。",
          "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}]
'''


def req(method, path, body=None, timeout=1800):
    r = urllib.request.Request(H + path, json.dumps(body).encode() if body is not None else None,
                               {"Content-Type": "application/json"}, method=method)
    return urllib.request.urlopen(r, timeout=timeout)


def api(method, path, body=None):
    with req(method, path, body) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def chat(sid, text, during=None):
    """發一條消息並讀完事件流；遇到確認卡片自動允許。during(events) 在事件流進行中被調用一次。"""
    events, fired = [], False
    with req("POST", f"/api/sessions/{sid}/chat", {"text": text}) as r:
        for line in r:
            line = line.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            events.append(ev)
            if ev["type"] == "approval":
                api("POST", f"/api/approvals/{ev['id']}", {"allow": True})
            if during and not fired and ev["type"] in ("tool_start", "reasoning", "text"):
                fired = True
                threading.Thread(target=during, daemon=True).start()
            if ev["type"] == "done":
                break
    return events


def steps(sid):
    db = sqlite3.connect(f"file:{DATA / 'horizon.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    rows = db.execute("select * from messages where session_id=? order by id", (sid,)).fetchall()
    db.close()
    return [dict(r) for r in rows]


def tool_calls(events, name):
    return [e for e in events if e["type"] == "tool_end" and e["name"] == name]


RESULTS = []


def case(name):
    def deco(fn):
        def run():
            t0 = time.time()
            try:
                detail = fn() or ""
                RESULTS.append((name, True, f"{detail} ({time.time() - t0:.0f}s)"))
            except AssertionError as e:
                RESULTS.append((name, False, str(e)))
            except Exception as e:  # noqa: BLE001
                RESULTS.append((name, False, f"{type(e).__name__}: {e}"))
            ok, msg = RESULTS[-1][1], RESULTS[-1][2]
            print(f"  {'PASS' if ok else 'FAIL'}  {name}  {msg}", flush=True)
        run.case_name = name
        return run
    return deco


def new_session(title):
    return api("POST", "/api/sessions", {"folder": str(FOLDER), "title": title})["id"]


@case("cache: 新一輪開頭不用重算上一輪（保留思考）")
def t_cache():
    sid = new_session("cache")
    chat(sid, "用一句話介紹 Python 的 GIL。")
    chat(sid, "那它對多執行緒程式有什麼影響？一句話。")
    a = [m for m in steps(sid) if m["role"] == "assistant"]
    first2 = next(m for m in a if m["turn"] == 2)
    t = json.loads(first2["meta"]).get("timings") or {}
    assert t.get("prompt_n", 9999) < 400, f"第 2 輪開頭預填了 {t.get('prompt_n')} tokens（快取命中 {t.get('cache_n')}）"
    return f"第 2 輪開頭只預填 {t.get('prompt_n')} tokens，命中 {t.get('cache_n')}"


@case("exec: run_python 計算並回報結果")
def t_exec():
    sid = new_session("exec")
    ev = chat(sid, "請用 run_python 計算 2 的 100 次方，告訴我結果。")
    calls = tool_calls(ev, "run_python") + tool_calls(ev, "run_command")
    assert calls and calls[0]["ok"], f"沒有成功調用 run_python：{[e.get('name') for e in ev if e['type'] == 'tool_end']}"
    answer = "".join(e.get("delta", "") for e in ev if e["type"] == "text")
    assert "1267650600228229401496703205376" in answer.replace(",", ""), f"答案不對：{answer[:200]}"
    return "結果正確"


@case("fs_edit: 精確修改檔案 + 輸出內容列表")
def t_edit():
    sid = new_session("edit")
    f = FOLDER / "fruit.txt"
    f.write_text("我喜歡吃 apple。\n今天天氣很好。\n", encoding="utf-8")
    ev = chat(sid, f"用 fs_edit 把 {f.name} 裏的 apple 改成 banana，其他內容不要動。")
    assert tool_calls(ev, "fs_edit"), "沒有調用 fs_edit"
    text = f.read_text(encoding="utf-8")
    assert text == "我喜歡吃 banana。\n今天天氣很好。\n", f"檔案內容不對：{text!r}"
    outs = api("GET", f"/api/sessions/{sid}/outputs")
    assert any(o["name"] == "fruit.txt" for o in outs), f"輸出內容裏沒有 fruit.txt：{outs}"
    return "檔案已正確修改，輸出內容列出 fruit.txt"


@case("inject: 任務進行中補充")
def t_inject():
    sid = new_session("inject")

    def supplement():
        time.sleep(1.0)
        api("POST", f"/api/sessions/{sid}/inject", {"text": "補充：最後的回答請在結尾加上「OK-INJECT」這幾個字。"})
    ev = chat(sid, "請用 fs_list 看一下目前資料夾有什麼檔案，然後用一句話告訴我。", during=supplement)
    assert any(e["type"] == "injected" for e in ev), "補充沒有被插入"
    answer = "".join(e.get("delta", "") for e in ev if e["type"] == "text")
    assert "OK-INJECT" in answer, f"模型沒有採納補充：{answer[-200:]}"
    return "補充已插入並被採納"


@case("effort: 切到極高後思考上限 / 輸出預留跟著換")
def t_effort():
    sid = new_session("effort")
    api("POST", "/api/settings", {"generation": {"reasoning_effort": "xhigh"}})
    try:
        chat(sid, "1+1 等於幾？只回答數字。")
        st = api("GET", f"/api/sessions/{sid}/debug")["steps"][-1]
        got = (st["stats"].get("effort"), st["stats"].get("think_cap"), st["params"]["max_tokens"])
        assert got == ("xhigh", 30000, 32768), f"參數不對：{got}"
    finally:
        api("POST", "/api/settings", {"generation": {"reasoning_effort": "high"}})
    return "xhigh / 30000 / 32768"


@case("plugin: 外掛工具自動載入並被調用")
def t_plugin():
    sid = new_session("plugin")
    ev = chat(sid, "請用 live_echo 工具處理文字 abc，並把工具返回的結果原樣告訴我。")
    calls = tool_calls(ev, "live_echo")
    assert calls and "LIVE-ECHO:cba" in calls[0]["result"], f"外掛沒被正確調用：{[e.get('name') for e in ev if e['type'] == 'tool_end']}"
    return "live_echo 返回 LIVE-ECHO:cba"


@case("web: web_fetch 讀網頁（需要網路）")
def t_web():
    sid = new_session("web")
    ev = chat(sid, "用 web_fetch 讀 https://docs.python.org/3/library/asyncio-task.html ，prompt 寫「asyncio.sleep 的作用」，然後用一句話回答 asyncio.sleep 是做什麼的。")
    calls = tool_calls(ev, "web_fetch")
    assert calls, "沒有調用 web_fetch"
    assert calls[0]["ok"], f"web_fetch 失敗：{calls[0]['result'][:200]}"
    assert any(e["type"] == "approval" for e in ev), "讀網頁前沒有彈確認卡片"
    return "讀取成功，且有確認卡片"


CASES = [t_cache, t_exec, t_edit, t_inject, t_effort, t_plugin, t_web]


def main():
    only = [a.lower() for a in sys.argv[1:]]
    todo = [c for c in CASES if not only or any(o in c.case_name.lower() for o in only)]
    FOLDER.mkdir(parents=True)
    PLUGIN.write_text(PLUGIN_CODE, encoding="utf-8")
    runner = TMP / "server.py"
    runner.write_text(SERVER.format(root=str(ROOT), port=PORT), encoding="utf-8")
    env = {**os.environ, "HORIZON_DATA": str(DATA), "PYTHONUTF8": "1"}
    log = open(TMP / "server.log", "w", encoding="utf-8")
    print(f"臨時目錄：{TMP}\n啟動 Horizon（端口 {PORT}）和模型……", flush=True)
    srv = subprocess.Popen([sys.executable.replace("pythonw.exe", "python.exe"), "-u", str(runner)], cwd=str(ROOT), env=env,
                           stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(240):
            time.sleep(2)
            text = (TMP / "server.log").read_text(encoding="utf-8", errors="replace")
            if "預熱完成" in text or "預熱失敗" in text:
                break
            if srv.poll() is not None or "Traceback" in text:
                raise SystemExit("Horizon 啟動失敗，見 " + str(TMP / "server.log"))
        print(f"就緒，開始 {len(todo)} 個場景：", flush=True)
        for c in todo:
            c()
    finally:
        try:
            req("POST", "/api/shutdown", {"stop_model": True}, timeout=10).read()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(8)
        srv.kill()
        PLUGIN.unlink(missing_ok=True)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} 通過")
    for name, ok, msg in RESULTS:
        print(f"  {'✓' if ok else '✗'} {name}：{msg}")
    shutil.rmtree(TMP, ignore_errors=True) if passed == len(RESULTS) else print(f"（失敗時保留臨時目錄供排查：{TMP}）")
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
