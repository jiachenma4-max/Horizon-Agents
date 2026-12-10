"use strict";
/* Horizon Agents 前端 —— 無框架、無外部依賴（完全離線）。 */

const $ = (s, el = document) => el.querySelector(s);
const h = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => {
  n = Number(n) || 0;
  if (window.I18N && I18N.lang === "en") return n >= 1000 ? (n / 1000).toFixed(1).replace(/\.0$/, "") + "k" : n.toLocaleString();
  if (n >= 10000) return (n / 10000).toFixed(1).replace(/\.0$/, "") + "萬";
  return n.toLocaleString();
};
const CHEV = '<svg class="chev" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>';
const COLORS = { system: "var(--c-system)", tools: "var(--c-tools)", pinned: "var(--c-pinned)", summary: "var(--c-summary)", history: "var(--c-history)", recall: "var(--c-recall)", reserve: "var(--c-reserve)" };

const S = { sessions: [], cur: null, busy: false, status: null, images: [], files: [], live: null,collapsedGroups: new Set(JSON.parse(localStorage.getItem("ha.collapsed") || "[]")), firstStatus: true, filter: "" };

async function api(path, opts = {}) {
  const r = await fetch(path, { method: opts.method || "GET", headers: { "Content-Type": "application/json" }, body: opts.body ? JSON.stringify(opts.body) : undefined });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
function toast(msg, ms = 2600) { const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden"); clearTimeout(t._t); t._t = setTimeout(() => t.classList.add("hidden"), ms); }

/* ================= Markdown ================= */
function inlineMd(src) {
  const codes = [];
  let s = src.replace(/`([^`\n]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
  s = esc(s);
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
       .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
       .replace(/~~([^~\n]+)~~/g, "<del>$1</del>")
       .replace(/\[([^\]\n]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${esc(codes[+i])}</code>`);
}
// 按縮排建巢狀列表：更深的縮排成為上一項的子列表；同層級切換有序 / 無序時另起一個列表
function buildList(items) {
  let html = "";
  let i = 0;
  const level = (start) => {
    const base = items[start].ind, ordered = items[start].ordered;
    const tag = ordered ? "ol" : "ul";
    const startAttr = ordered && items[start].start > 1 ? ` start="${items[start].start}"` : "";
    let s = `<${tag}${startAttr}>`;
    let open = false;
    while (i < items.length && items[i].ind >= base) {
      const it = items[i];
      if (it.ind > base) { s += level(i); continue; }
      if (it.ordered !== ordered) break;
      if (open) s += "</li>";
      s += "<li>" + it.text.split("\n").map(inlineMd).join("<br>");
      open = true;
      i++;
    }
    return s + (open ? "</li>" : "") + `</${tag}>`;
  };
  while (i < items.length) html += level(i);
  return html;
}
function md(text) {
  const lines = String(text || "").replace(/\r/g, "").split("\n");
  const out = [];
  let para = [];
  const flush = () => { if (para.length) { out.push("<p>" + para.map(inlineMd).join("<br>") + "</p>"); para = []; } };
  for (let i = 0; i < lines.length; i++) {
    const L = lines[i];
    let m;
    if ((m = L.match(/^\s*```\s*([\w+#.-]*)/))) {
      flush();
      const lang = m[1]; const buf = [];
      i++;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) buf.push(lines[i++]);
      out.push(`<pre>${lang ? `<span class="lang">${esc(lang)}</span>` : ""}<button class="copy">複製</button><code>${esc(buf.join("\n"))}</code></pre>`);
      continue;
    }
    if (/\|/.test(L) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1])) {
      flush();
      const cells = (row) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
      const head = cells(L); i += 2; const rows = [];
      while (i < lines.length && /\|/.test(lines[i]) && lines[i].trim()) rows.push(cells(lines[i++]));
      i--;
      out.push("<table><thead><tr>" + head.map((c) => `<th>${inlineMd(c)}</th>`).join("") + "</tr></thead><tbody>" +
        rows.map((r) => "<tr>" + r.map((c) => `<td>${inlineMd(c)}</td>`).join("") + "</tr>").join("") + "</tbody></table>");
      continue;
    }
    if ((m = L.match(/^(#{1,6})\s+(.*)$/))) { flush(); const n = Math.min(m[1].length, 4); out.push(`<h${n}>${inlineMd(m[2])}</h${n}>`); continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(L)) { flush(); out.push("<hr>"); continue; }
    if (/^\s*>/.test(L)) {
      flush(); const buf = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) buf.push(lines[i++].replace(/^\s*>\s?/, ""));
      i--; out.push("<blockquote>" + md(buf.join("\n")) + "</blockquote>"); continue;
    }
    if ((m = L.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/))) {
      flush();
      const items = [];
      while (i < lines.length) {
        const mm = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
        if (mm) { items.push({ ind: mm[1].replace(/\t/g, "    ").length, ordered: /\d/.test(mm[2]), start: parseInt(mm[2], 10), text: mm[3] }); i++; }
        else if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && items.length) { items[items.length - 1].text += "\n" + lines[i].trim(); i++; }
        else if (!lines[i].trim() && i + 1 < lines.length && /^(\s*)([-*+]|\d+[.)])\s+/.test(lines[i + 1])) { i++; } // 列表項之間的空行
        else break;
      }
      i--;
      out.push(buildList(items));
      continue;
    }
    if (!L.trim()) { flush(); continue; }
    para.push(L);
  }
  flush();
  return out.join("");
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("pre .copy");
  if (b) { navigator.clipboard.writeText(b.parentElement.querySelector("code").textContent); b.textContent = "已複製"; setTimeout(() => (b.textContent = "複製"), 1200); }
  const img = e.target.closest(".bubble img, .auto-imgs img, .arts img");
  if (img) openModal("圖片", `<img src="${img.src}" style="max-width:100%;border-radius:10px">`);
});

/* ================= 會話列表 ================= */
async function loadSessions() {
  S.sessions = await api("/api/sessions");
  renderSessions();
}
const baseName = (p) => String(p || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p;
const FOLDER_SVG = '<svg viewBox="0 0 24 24"><path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v7.5a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/></svg>';
const CHECK_SVG = '<svg class="ck" viewBox="0 0 24 24"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';

function renderSessions() {
  const box = $("#sessionList");
  box.innerHTML = "";
  const groups = new Map();
  for (const s of S.sessions) {
    if (S.filter && !s.title.toLowerCase().includes(S.filter)) continue;
    const key = s.folder || s.project;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(s);
  }
  for (const [proj, list] of groups) {
    const label = list[0].folder ? baseName(list[0].folder) : proj;
    const gh = h("div", "group-h" + (S.collapsedGroups.has(proj) ? " collapsed" : ""), `<span>${esc(label)}</span><svg viewBox="0 0 24 24"><path d="m7 10 5 5 5-5"/></svg>`);
    gh.title = proj;
    gh.onclick = () => { S.collapsedGroups.has(proj) ? S.collapsedGroups.delete(proj) : S.collapsedGroups.add(proj); localStorage.setItem("ha.collapsed", JSON.stringify([...S.collapsedGroups])); renderSessions(); };
    box.appendChild(gh);
    if (S.collapsedGroups.has(proj)) continue;
    for (const s of list) {
      const running = S.status && S.status.running_session === s.id;
      const el = h("div", "sess" + (S.cur && S.cur.id === s.id ? " active" : ""), `${running ? '<span class="spin-dot"></span>' : ""}<span class="t">${esc(s.title)}</span><button class="more" title="更多">⋯</button>`);
      el.onclick = (e) => { if (e.target.closest(".more")) { openSession(s.id).then(() => toggleTitleMenu(true)); return; } openSession(s.id); };
      box.appendChild(el);
    }
  }
}

/* ================= 打開會話 / 渲染歷史 ================= */
async function openSession(id) {
  const data = await api(`/api/sessions/${id}`);
  detachStream();
  S.cur = data.session;
  S.curFolder = data.folder;
  localStorage.setItem("ha.cur", id);
  renderLocalOnly();
  $("#sessionTitle").textContent = S.cur.title;
  $("#landing").classList.add("hidden");
  const lt = data.live_turn;
  // 這個會話正在運行：正在跑的那一輪不從歷史畫，改為接上實時事件（重播 + 跟隨）
  renderTranscript(lt == null ? data.messages : data.messages.filter((m) => m.turn !== lt));
  renderSessions();
  renderFolderUI();
  refreshContext();
  loadMemories();
  loadOutputs();
  if (lt != null) {
    const first = data.messages.find((m) => m.turn === lt && m.role === "user" && !(m.meta && (m.meta.auto || m.meta.inject)));
    const turn = h("div", "turn");
    if (first) turn.appendChild(userBubble(first.content));
    $("#empty").classList.add("hidden");
    $("#transcript").appendChild(turn);
    scrollBottom(true);
    attachLive(turn);
  } else {
    // 模型在跑別的會話：這裏的輸入框發送會提示「正在處理另一個會話」
    setBusy(!!(S.status && S.status.busy));
  }
}

/* ================= 工作資料夾 ================= */
const curFolder = () => (S.cur ? S.curFolder : S.draftFolder);
async function loadFolders() {
  S.folders = await api("/api/folders");
  if (!S.draftFolder || !S.folders.recent.some((f) => f.path === S.draftFolder.path)) {
    if (!S.draftFolder) S.draftFolder = S.folders.default;
  }
}
async function enterDraft(folder) {
  detachStream();
  setBusy(!!(S.status && S.status.busy));
  S.cur = null; S.curFolder = null; S.draftMode = "ask";
  localStorage.removeItem("ha.cur");
  renderMode();
  await loadFolders();
  if (folder) S.draftFolder = folder;
  $("#sessionTitle").textContent = "新對話";
  $("#transcript").innerHTML = "";
  $("#empty").classList.add("hidden");
  $("#landing").classList.remove("hidden");
  renderSessions();
  renderFolderUI();
  updateContext(null);
  $("#memList").innerHTML = "";
  $("#input").focus();
}
function folderRows(container, onPick, closeAfter) {
  container.innerHTML = "";
  const cur = curFolder();
  // 和 Claude Code 一樣只列 3 個；目前選中的資料夾一定在列表裏
  const MAX_FOLDERS = 3;
  let list = (S.folders?.recent || []).slice(0, MAX_FOLDERS);
  if (cur && !list.some((f) => f.path === cur.path)) {
    list = [cur, ...(S.folders?.recent || []).filter((f) => f.path !== cur.path)].slice(0, MAX_FOLDERS);
  }
  for (const f of list) {
    const row = h("button", "land-row" + (cur && f.path === cur.path ? " sel" : ""), `${FOLDER_SVG}<span class="nm">${esc(f.name)}</span><span class="x" title="從列表移除">✕</span>${CHECK_SVG}`);
    row.title = f.path;
    row.onclick = async (e) => {
      if (e.target.closest(".x")) { e.stopPropagation(); await api("/api/folders/forget", { method: "POST", body: { path: f.path } }); await loadFolders(); folderRows(container, onPick, closeAfter); return; }
      onPick(f);
    };
    container.appendChild(row);
  }
  return list.length;
}
// 「選擇資料夾」選單：搜尋框、最近使用（前 5 個 + 「更多 N」）、瀏覽其他資料夾
const PLUS_SVG = '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>';
const CHEV_R_SVG = '<svg class="chev" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>';
function allFolders() {
  const cur = curFolder();
  const list = [...(S.folders?.recent || [])];
  if (cur && !list.some((f) => f.path === cur.path)) list.unshift(cur);
  return list;
}
function renderFolderPicker(box, onPick, onBrowse, onClose) {
  box.innerHTML = "";
  const search = h("input", "fp-search");
  search.placeholder = "搜尋資料夾";
  search.spellcheck = false;
  const list = h("div", "fp-list");
  const SHOW = 5;
  let expanded = false;
  const matches = () => {
    const q = search.value.trim().toLowerCase();
    return allFolders().filter((f) => !q || f.name.toLowerCase().includes(q) || f.path.toLowerCase().includes(q));
  };
  const draw = () => {
    list.innerHTML = "";
    const cur = curFolder();
    let items = matches();
    const hidden = !search.value.trim() && !expanded && items.length > SHOW + 1 ? items.length - SHOW : 0;
    if (hidden) items = items.slice(0, SHOW);
    if (!items.length) list.appendChild(h("div", "fp-empty", "沒有符合的資料夾"));
    for (const f of items) {
      const row = h("button", "land-row" + (cur && f.path === cur.path ? " sel" : ""), `${FOLDER_SVG}<span class="nm">${esc(f.name)}</span><span class="x" title="從列表移除">✕</span>${CHECK_SVG}`);
      row.title = f.path;
      row.onclick = async (e) => {
        e.stopPropagation();
        if (e.target.closest(".x")) {
          await api("/api/folders/forget", { method: "POST", body: { path: f.path } });
          await loadFolders(); draw(); renderFolderUI();
          return;
        }
        onPick(f);
      };
      list.appendChild(row);
    }
    if (hidden) {
      const more = h("button", "land-row muted fp-more", `<span class="nm">更多</span><span class="fp-count">${hidden}</span>${CHEV_R_SVG}`);
      more.onclick = (e) => { e.stopPropagation(); expanded = true; draw(); };
      list.appendChild(more);
    }
  };
  search.oninput = draw;
  search.onkeydown = (e) => {
    if (e.key === "Enter") { e.preventDefault(); const first = matches()[0]; if (first) onPick(first); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); }
  };
  search.onclick = (e) => e.stopPropagation();
  const browse = h("button", "land-row muted", `${PLUS_SVG}<span>瀏覽其他資料夾…</span>`);
  browse.onclick = (e) => { e.stopPropagation(); onBrowse(); };
  box.append(search, h("div", "fp-label", "最近使用"), list, h("div", "land-sep"), browse);
  draw();
  setTimeout(() => search.focus(), 0);
}
function closeFolderPop() {
  $("#folderPop").classList.add("hidden");
  $("#btnPick").classList.remove("open");
}
async function pickFolder() {
  toast("已打開資料夾選擇視窗（可能在瀏覽器後面）", 3000);
  const r = await api("/api/folders/pick", { method: "POST", body: { initial: curFolder()?.path } });
  if (r.cancelled) return null;
  await loadFolders();
  return r;
}
function renderFolderUI() {
  const f = curFolder();
  // 輸入框下方的資料夾標籤
  $("#folderChipName").textContent = f ? f.name : "—";
  $("#folderChip").title = f ? f.path + (S.cur ? "（點擊在檔案總管開啟）" : "（點擊切換資料夾）") : "";
  $("#folderChip").querySelector(".chev-d").style.display = S.cur ? "none" : "";
  // 新對話頁
  if (!S.cur) {
    folderRows($("#folderList"), (pick) => { S.draftFolder = pick; renderFolderUI(); }, false);
  }
  const instr = f && f.instructions;
  $("#instrLabel").textContent = instr ? "編輯指示" : "新增指示";
  $("#instrHint").textContent = instr ? instr : "建立 HORIZON.md";
  // 右欄
  $("#envFolderName").textContent = f ? f.name : (S.cur ? S.cur.project : "—");
  $("#envFolderParent").textContent = f && f.parent ? " · " + f.parent : "";
  $("#envFolder").title = f ? f.path + "\n點擊在檔案總管中開啟" : "";
  $("#envInstrVal").textContent = instr ? instr : "新增";
  renderLocalOnly();
  $("#tierL4").textContent = [f?.path, ...(S.status?.roots || [])].filter((x, i, a) => x && a.indexOf(x) === i).join("；");
}
async function editInstructions() {
  const f = curFolder();
  if (!f) return toast("先選一個工作資料夾");
  const d = await api(`/api/folders/instructions?path=${encodeURIComponent(f.path)}`);
  openModal(d.exists ? `指示 · ${baseName(d.file)}` : "新增指示", `<div class="meta-line">${esc(d.target)} —— 每次對話都會放進系統提示，告訴模型這個資料夾的背景和規矩。</div><textarea class="instr-edit" id="instrText"></textarea><div class="actions"><button class="btn" id="instrCancel">取消</button><button class="btn primary" id="instrSave">${d.exists ? "保存" : "建立"}</button></div>`);
  $("#instrText").value = d.content;
  $("#instrText").focus();
  $("#instrCancel").onclick = closeModal;
  $("#instrSave").onclick = async () => {
    await api("/api/folders/instructions", { method: "POST", body: { path: f.path, content: $("#instrText").value } });
    closeModal(); toast("已保存，下一條消息起生效");
    f.instructions = baseName((await api(`/api/folders/instructions?path=${encodeURIComponent(f.path)}`)).file);
    renderFolderUI(); refreshContext();
  };
}

function argSummary(name, raw) {
  let a = raw;
  try { a = typeof raw === "string" ? JSON.parse(raw || "{}") : raw || {}; } catch { return String(raw).slice(0, 80); }
  if (name === "run_python" && !a.file && a.code) return a.code.split("\n").find((l) => l.trim() && !l.startsWith("import ")) || "（Python 程式碼）";
  for (const k of ["command", "query", "url", "question", "path", "file", "pattern", "job_id", "title", "target", "name", "id"]) if (a[k] != null && a[k] !== "") return k === "id" ? `#${a[k]}` : String(a[k]);
  return "";
}
// 工具結果：fs_edit 的差異按行上色，其他照原文
function renderResult(pre, name, res) {
  pre.textContent = "";
  if (name !== "fs_edit" || !res) { pre.textContent = res ?? ""; return; }
  for (const line of String(res).split("\n")) {
    const cls = line.startsWith("+++") || line.startsWith("---") ? "dh" : line.startsWith("+") ? "da" : line.startsWith("-") ? "dd" : line.startsWith("@@") ? "dh" : "";
    const s = document.createElement("span"); if (cls) s.className = cls; s.textContent = line + "\n"; pre.appendChild(s);
  }
}
function toolRow(name, args, state, ms, result) {
  const wrap = h("div", "toolwrap");
  const arg = argSummary(name, args);
  const row = h("div", "row", `<span class="tdot ${state}"></span><span class="name">${esc(name)}</span><span class="arg">${esc(arg)}</span><span class="dur">${ms != null ? (ms / 1000).toFixed(1) + "s" : ""}</span>${CHEV}`);
  const det = h("div", "detail hidden");
  det.innerHTML = `<div class="lbl">參數</div><pre>${esc(prettyJson(args))}</pre><div class="lbl">結果</div><pre class="res">${esc(result ?? "執行中…")}</pre>`;
  row.onclick = () => { row.classList.toggle("open"); det.classList.toggle("hidden"); };
  wrap.append(row, det);
  wrap._set = (st, ms2, res) => {
    row.querySelector(".tdot").className = "tdot " + st;
    row.querySelector(".dur").textContent = ms2 != null ? (ms2 / 1000).toFixed(1) + "s" : "";
    renderResult(det.querySelector(".res"), name, res);
    const m = name === "fs_edit" && st === "ok" && /\+(\d+) −(\d+) 行/.exec(res || "");
    if (m) { const d = h("span", "diffstat", `<i class="add">+${m[1]}</i> <i class="del">−${m[2]}</i>`); row.insertBefore(d, row.querySelector(".dur")); }
  };
  if (result != null) wrap._set(state, ms, result);
  return wrap;
}
// Codex 等工具產出的檔案：圖片 / GIF 直接顯示，影片可播放，其他檔案給連結
function artifactGallery(arts) {
  const box = h("div", "arts");
  for (const a of arts || []) {
    if (a.kind === "image") {
      const fig = h("figure", "art");
      const img = Object.assign(h("img"), { src: a.url, alt: a.name });
      fig.append(img, h("figcaption", "", esc(a.name)));
      box.appendChild(fig);
    } else if (a.kind === "video") {
      const fig = h("figure", "art");
      const v = Object.assign(h("video"), { src: a.url, controls: true, loop: true, muted: true });
      fig.append(v, h("figcaption", "", esc(a.name)));
      box.appendChild(fig);
    } else {
      box.appendChild(h("a", "art-file", `${esc(a.name)} <span>${Math.max(1, Math.round(a.size / 1024))} KB</span>`)).href = a.url;
    }
  }
  return box;
}
function prettyJson(s) { try { return JSON.stringify(typeof s === "string" ? JSON.parse(s) : s, null, 2); } catch { return String(s); } }
function planCard(items) {
  const c = h("div", "plan");
  c._set = (its) => { c.innerHTML = (its || []).map((it) => `<div class="plan-item ${esc(it.status)}"><span class="pc"></span><span class="pt">${esc(it.content)}</span></div>`).join(""); };
  c._set(items);
  return c;
}
function thinkRow(text, label, open) {
  const wrap = h("div", "thinkwrap");
  const row = h("div", "row" + (open ? " open" : ""), `<span class="think-ic">✻</span><span class="tl">${esc(label)}</span>${CHEV}`);
  const det = h("div", "detail think" + (open ? "" : " hidden"));
  det.textContent = text || "";
  row.onclick = () => { row.classList.toggle("open"); det.classList.toggle("hidden"); };
  wrap.append(row, det);
  wrap._det = det; wrap._label = (t) => (row.querySelector(".tl").textContent = t);
  return wrap;
}
function timingLine(meta) {
  const t = (meta && meta.timings) || {};
  const parts = [];
  if (t.predicted_per_second) parts.push(`生成 ${t.predicted_per_second.toFixed(1)} t/s`);
  if (t.prompt_n != null && t.prompt_per_second) parts.push(`預填 ${fmt(t.prompt_n)} tokens @ ${Math.round(t.prompt_per_second)} t/s`);
  if (t.cache_n) parts.push(`快取命中 ${fmt(t.cache_n)}`);
  if (t.draft_n) parts.push(`MTP 接受 ${Math.round((100 * (t.draft_n_accepted || 0)) / t.draft_n)}%`);
  if (meta && meta.ttft) parts.push(`首字 ${meta.ttft}s`);
  return parts.length ? h("div", "timing", parts.join(" · ")) : null;
}
function userBubble(content) {
  const wrap = h("div", "msg-user");
  const b = h("div", "bubble");
  if (Array.isArray(content)) {
    const imgs = content.filter((p) => p.type === "image");
    if (imgs.length) { const box = h("div", "imgs"); imgs.forEach((p) => box.appendChild(Object.assign(h("img"), { src: p.url || p.data, title: p.name || "" }))); b.appendChild(box); }
    const t = content.filter((p) => p.type === "text").map((p) => p.text).join("\n");
    if (t) appendUserText(b, t);
  } else appendUserText(b, content || "");
  wrap.appendChild(b);
  return wrap;
}
// 「[附件] 檔名：路徑」行顯示成文件卡片，其餘照常（含引用塊）
function appendUserText(el, text) {
  const files = [];
  const rest = String(text).split("\n").filter((l) => {
    const m = l.match(/^\[附件\] (.+?)：(.+)$/);
    if (m) { files.push({ name: m[1], path: m[2] }); return false; }
    return true;
  }).join("\n").trim();
  if (files.length) {
    const box = h("div", "files");
    files.forEach((f) => box.appendChild(h("div", "file-chip", `${fileIcon(f.name)}<span class="fname" title="${esc(f.path)}">${esc(f.name)}</span>`)));
    el.appendChild(box);
  }
  if (rest) appendQuotedText(el, rest);
}
// 用戶消息裏「> 」開頭的段落顯示成引用塊
function appendQuotedText(el, text) {
  const blocks = String(text).split(/\n{2,}/);
  let plain = [];
  const flush = () => { if (plain.length) { el.appendChild(document.createTextNode(plain.join("\n\n"))); plain = []; } };
  for (const blk of blocks) {
    const lines = blk.split("\n");
    if (lines.every((l) => l.startsWith(">"))) {
      flush();
      const q = h("blockquote");
      q.textContent = lines.map((l) => l.replace(/^>\s?/, "")).join("\n");
      el.appendChild(q);
    } else plain.push(blk);
  }
  flush();
}

function renderTranscript(messages) {
  const box = $("#transcript");
  box.innerHTML = "";
  $("#empty").classList.toggle("hidden", messages.length > 0);
  const byTurn = new Map();
  for (const m of messages) { if (!byTurn.has(m.turn)) byTurn.set(m.turn, []); byTurn.get(m.turn).push(m); }
  let prevArchived = false;
  for (const [, msgs] of byTurn) {
    const archived = msgs.every((m) => m.archived);
    if (archived && !prevArchived) box.appendChild(h("div", "archived-tag", "以下輪次已壓縮歸檔到 L2（模型看到的是階段摘要）"));
    if (!archived && prevArchived) box.appendChild(h("div", "archived-tag", "以下輪次在 L1 工作記憶中"));
    prevArchived = archived;
    const turn = h("div", "turn" + (archived ? " archived" : ""));
    const results = new Map(msgs.filter((m) => m.role === "tool").map((m) => [m.tool_call_id, m]));
    // 一輪只畫一張計劃卡：放在最後一次 update_plan 的位置，顯示最終狀態（和實時畫面一致）
    let lastPlanId = null;
    for (const m of msgs) for (const c of m.tool_calls || []) if (c.function.name === "update_plan") lastPlanId = c.id;
    let lastMeta = null;
    for (const m of msgs) {
      if (m.role === "user") {
        if (m.meta && m.meta.auto) {
          const box2 = h("div", "auto-imgs");
          (m.content || []).filter((p) => p.type === "image").forEach((p) => box2.appendChild(Object.assign(h("img"), { src: p.url })));
          turn.appendChild(box2);
        } else {
          const ub = userBubble(m.content);
          if (m.meta && m.meta.inject) markInjected(ub, m.meta.now);
          turn.appendChild(ub);
        }
      } else if (m.role === "assistant") {
        if (m.reasoning) turn.appendChild(thinkRow(m.reasoning, m.meta && m.meta.think_s ? `已思考 ${m.meta.think_s}s` : "思考過程", false));
        if (m.content) { const d = h("div", "md"); d.innerHTML = md(m.content); turn.appendChild(d); }
        for (const c of m.tool_calls || []) {
          const r = results.get(c.id);
          if (c.function.name === "update_plan") {
            if (c.id !== lastPlanId) continue;
            let items = []; try { items = JSON.parse(c.function.arguments).items || []; } catch {}
            turn.appendChild(planCard(items));
          } else {
            turn.appendChild(toolRow(c.function.name, c.function.arguments, r ? (r.meta && r.meta.ok === false ? "err" : "ok") : "err", r && r.meta ? r.meta.ms : null, r ? r.content : "（沒有結果）"));
            if (r && r.meta && r.meta.artifacts) turn.appendChild(artifactGallery(r.meta.artifacts));
          }
        }
        lastMeta = m.meta;
      }
    }
    const tl = timingLine(lastMeta);
    if (tl) turn.appendChild(tl);
    box.appendChild(turn);
  }
  scrollBottom(true);
}
// 使用者停在底部時跟隨新內容；往上翻閱時不打擾
S.stick = true;
function scrollBottom(force) {
  const sc = $("#scroller");
  if (force) S.stick = true;
  if (S.stick) sc.scrollTop = sc.scrollHeight;
}

/* ================= 發送 / 流式 ================= */
function composerHasContent() { return !!($("#input").value.trim() || S.images.length || S.files.length || (S.quotes && S.quotes.length)); }
// 取出輸入框裏的全部內容（文字 + 引用 + 圖片 + 文件）並清空
function takeComposer() {
  let text = $("#input").value.trim();
  if (S.quotes.length) { text = S.quotes.map(quoteText).join("\n\n") + (text ? "\n\n" + text : ""); S.quotes = []; renderQuotes(); }
  const c = { text, images: S.images.slice(), files: S.files.slice() };
  S.images = []; S.files = []; renderAttach();
  $("#input").value = ""; autosize();
  return c;
}
function restoreComposer(text, images = [], files = []) {
  const cur = $("#input").value.trim();
  $("#input").value = [text, cur].filter(Boolean).join("\n\n");
  S.images.push(...images); S.files.push(...files); renderAttach(); autosize();
}
// 上傳文件到 data/uploads，返回附在消息後面的「[附件] 檔名：路徑」行，模型用 doc_read 讀
async function uploadFiles(files) {
  if (!files.length) return "";
  const lines = [];
  for (const f of files) {
    const r = await api("/api/upload", { method: "POST", body: { name: f.name, data: f.data } });
    lines.push(`[附件] ${r.name}：${r.path}`);
  }
  return "\n\n" + lines.join("\n");
}

// 模型運行中按發送：作為「補充」排隊，模型下一步開始前插入；now=true 立即中止當前這一步並插入
async function sendSupplement(now) {
  if (!S.live || !S.cur || S.live.sid !== S.cur.id) { toast("模型正在處理另一個會話：等它完成，或先停止它"); return; }
  const c = takeComposer();
  let text = c.text;
  try { text += await uploadFiles(c.files); }
  catch (e) { restoreComposer(c.text, c.images, c.files); toast("上傳失敗：" + e.message, 4000); return; }
  text = text.trim();
  try {
    const r = await api(`/api/sessions/${S.cur.id}/inject`, { method: "POST", body: { text, images: c.images, now } });
    S.live.addQueued(r.qid, text, c.images, now);
  } catch (e) {
    restoreComposer(text, c.images);
    if (/沒有在運行/.test(e.message)) { S.sendAfterDone = true; toast("這一輪剛好結束，這條消息會作為新消息發送"); }
    else toast(e.message, 4000);
  }
}

async function send(opts = {}) {
  if (!composerHasContent()) return;
  if (S.busy) return sendSupplement(!!opts.now);
  if (!S.status || !S.status.server.ok) { toast("模型服務還沒就緒：點左下角「啟動」，等狀態變成「運行中」"); return; }
  const c = takeComposer();
  let text = c.text;
  try { text = (text + await uploadFiles(c.files)).trim(); }
  catch (e) { restoreComposer(c.text, c.images, c.files); toast("上傳失敗：" + e.message, 4000); return; }
  if (!S.cur) {
    // 第一條消息才真正建立會話，綁定在新對話頁選中的資料夾
    const f = S.draftFolder;
    try { S.cur = await api("/api/sessions", { method: "POST", body: { folder: f?.path, mode: S.draftMode } }); }
    catch (e) { toast(e.message, 4000); return; }
    S.curFolder = f;
    localStorage.setItem("ha.cur", S.cur.id);
    $("#landing").classList.add("hidden");
    $("#sessionTitle").textContent = text.slice(0, 28) || "新對話";
    loadSessions(); renderFolderUI();
  }
  const images = c.images;
  $("#empty").classList.add("hidden");
  const turn = h("div", "turn");
  turn.appendChild(userBubble(images.length ? [...images.map((i) => ({ type: "image", data: i.data, name: i.name })), { type: "text", text }] : text));
  $("#transcript").appendChild(turn);
  scrollBottom(true);
  const sid = S.cur.id;
  await runStream(turn, (signal) => fetch(`/api/sessions/${sid}/chat`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, images }), signal }));
}

// 頁面目前跟隨的那一輪：切換會話 / 新對話時斷開（伺服器那邊照常跑完），回來時重新接上
S.streamGen = 0;
function detachStream() {
  S.streamGen++;
  if (S.streamAbort) { S.streamAbort.abort(); S.streamAbort = null; }
  S.live = null;
}
// 重新打開視窗、切回正在運行的會話：從伺服器的事件記錄重播這一輪，再實時跟隨
async function attachLive(turnEl) {
  const sid = S.cur.id;
  await runStream(turnEl, (signal) => fetch(`/api/sessions/${sid}/live`, { signal }), true);
}

// 接收一輪的事件流並畫到 turn 裏。send() 和 attachLive() 共用
async function runStream(turn, open, attached) {
  detachStream();
  const gen = S.streamGen;
  const mine = () => gen === S.streamGen;
  const ctrl = new AbortController();
  S.streamAbort = ctrl;
  setBusy(true);

  const live = h("div", "live", `<span class="spinner"><i></i><i></i><i></i><i></i></span><span class="phase">連接模型…</span><span class="secs"></span>`);
  turn.appendChild(live);
  const t0 = Date.now();
  let phaseT0 = Date.now();
  const tick = setInterval(() => { live.querySelector(".secs").textContent = Math.round((Date.now() - t0) / 1000) + "s"; }, 500);
  const setPhase = (p) => { live.querySelector(".phase").textContent = p; };
  const place = (el) => turn.insertBefore(el, live);
  // 排隊中的補充顯示在進度行下方；真正插入對話時移到插入的位置
  const qbox = h("div", "queue-box");
  turn.appendChild(qbox);
  const queued = new Map();
  S.live = {
    sid: S.cur.id,
    addQueued(qid, qtext, qimages, now) {
      const el = queuedBubble(qid, qtext, qimages, now);
      queued.set(qid, el); qbox.appendChild(el); scrollBottom(true);
    },
  };

  let step = null;
  const tools = {};
  const approvals = {};
  let plan = null;
  let lastAssistant = null;
  let renderPending = false;
  const newStep = () => { step = { think: null, thinkT0: null, text: null, buf: "" }; };
  const endThink = () => {
    if (step && step.think && !step.thinkDone) { step.thinkDone = true; const s = ((Date.now() - step.thinkT0) / 1000).toFixed(0); step.think._label(`已思考 ${s}s`); }
  };
  const flushText = () => { renderPending = false; if (step && step.text) { step.text.innerHTML = md(step.buf); scrollBottom(); } };

  const handle = (ev) => {
    if (!mine()) return;  // 已經切到別的會話：這條流不再動頁面
    switch (ev.type) {
      case "title": S.cur.title = ev.title; $("#sessionTitle").textContent = ev.title; loadSessions(); break;
      case "context": updateContext(ev.stats); break;
      case "step_start": newStep(); setPhase("等待模型…"); phaseT0 = Date.now(); break;
      case "reasoning":
        if (!step.think) { step.think = thinkRow("", "思考中…", false); step.thinkT0 = Date.now(); place(step.think); setPhase("思考中…"); }
        step.think._det.textContent += ev.delta;
        break;
      case "text":
        endThink();
        if (!step.text) { step.text = h("div", "md"); place(step.text); setPhase("回答中…"); }
        step.buf += ev.delta;
        if (!renderPending) { renderPending = true; requestAnimationFrame(flushText); }
        break;
      case "tool_pending": endThink(); setPhase(`準備調用 ${ev.name}…`); break;
      case "tool_start":
        endThink();
        if (ev.name === "update_plan") {
          let items = []; try { items = JSON.parse(ev.args).items || []; } catch {}
          if (!plan) { plan = planCard(items); place(plan); } else { plan._set(items); turn.insertBefore(plan, live); }
          tools[ev.id] = { plan: true };
        } else { const r = toolRow(ev.name, ev.args, "run", null, null); tools[ev.id] = r; place(r); }
        if (OUTPUT_TOOLS.includes(ev.name)) markEditing(ev.args);
        setPhase(`執行 ${ev.name}…`);
        scrollBottom();
        break;
      case "tool_end": {
        const r = tools[ev.id];
        if (r && r._set) r._set(ev.ok ? "ok" : "err", ev.ms, ev.result);
        if (OUTPUT_TOOLS.includes(ev.name) || (ev.artifacts && ev.artifacts.length)) loadOutputs();
        if (ev.artifacts && ev.artifacts.length) { const g = artifactGallery(ev.artifacts); if (r && r.parentNode) r.after(g); else place(g); }
        if (ev.plan && plan) plan._set(ev.plan);
        if (ev.compact) refreshContext();
        setPhase("等待模型…");
        break;
      }
      case "assistant_done": endThink(); flushText(); lastAssistant = ev; break;
      case "compact_start": place(notice("⟲", `Harness 正在壓縮第 ${ev.turns[0]}–${ev.turns[1]} 輪（${fmt(ev.tokens)} tokens）到 L2…`)); setPhase("壓縮記憶…"); break;
      case "compact_done": place(notice("⟲", `已壓縮第 ${ev.turns[0]}–${ev.turns[1]} 輪：釋放 ${fmt(ev.freed)} tokens → 摘要 #${ev.summary_id}（${fmt(ev.summary_tokens)} tokens），原文 #${ev.archive_id}`)); loadMemories(); break;
      case "notice": place(notice("ⓘ", ev.text)); break;
      case "phase": setPhase(ev.text); break;
      case "approval": { const c = approvalCard(ev); c._kind = ev.kind || "cloud"; approvals[ev.id] = c; place(c); setPhase({ exec: "等待你確認執行命令…", web: "等待你確認上網…", plugin: "等待你確認外掛調用…", computer: "等待你確認操作視窗…", plan: "等待你批准計劃…" }[c._kind] || "等待你確認雲端調用…"); break; }
      case "mode": if (S.cur && S.cur.id === S.live.sid) { S.cur.state = { ...(S.cur.state || {}), perm_mode: ev.mode }; renderMode(); } break;
      case "approval_done": { const c = approvals[ev.id]; if (c) c._done(ev.allow, ev.mode); setPhase(!ev.allow ? "等待模型…" : { exec: "執行中…", web: "連線中…", plugin: "執行外掛…", computer: "操作視窗中…", plan: "等待模型…" }[c && c._kind] || "雲端思考中…"); break; }
      case "step_discard": if (step) { if (step.think) step.think.remove(); if (step.text) step.text.remove(); } step = null; newStep(); break;
      case "injected": {
        let el = queued.get(ev.qid);
        queued.delete(ev.qid);
        if (!el) el = userBubble(ev.text || "");
        markInjected(el, ev.now);
        place(el); setPhase("帶上補充，等待模型…");
        // 新的一步開始：之前的思考 / 文字塊不再追加
        step = null; newStep();
        break;
      }
      case "inject_dropped": {
        const texts = [];
        for (const it of ev.items || []) { const el = queued.get(it.qid); if (el) el.remove(); queued.delete(it.qid); if (it.text) texts.push(it.text); }
        if (texts.length) { restoreComposer(texts.join("\n\n")); toast("任務已結束，還沒插入的補充已放回輸入框", 4000); }
        break;
      }
      case "error": place(notice("✕", ev.text, true)); break;
      case "done":
        clearInterval(tick); live.remove(); qbox.remove(); S.live = null; S.streamAbort = null;
        if (lastAssistant) { const tl = timingLine({ timings: lastAssistant.timings, ttft: lastAssistant.ttft }); if (tl) turn.appendChild(tl); }
        setBusy(false); refreshContext(); loadMemories(); loadSessions(); loadOutputs(); pollStatus();
        if (S.sendAfterDone) { S.sendAfterDone = false; setTimeout(() => send(), 60); }
        break;
    }
  };

  const handleAndScroll = (ev) => { handle(ev); if (ev.type !== "done" && mine()) scrollBottom(); };
  try {
    const resp = await open(ctrl.signal);
    if (attached && resp.status === 409) {
      // 剛好在接上之前結束了：直接重新載入這個會話
      clearInterval(tick); live.remove(); qbox.remove();
      if (mine()) { S.live = null; S.streamAbort = null; setBusy(false); openSession(S.cur.id); }
      return;
    }
    if (!resp.ok) { const e = await resp.json().catch(() => ({})); throw new Error(e.error || resp.statusText); }
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, idx); buf = buf.slice(idx + 2);
        const line = chunk.split("\n").find((l) => l.startsWith("data:"));
        if (!line) continue;
        try { handleAndScroll(JSON.parse(line.slice(5))); } catch (e) { console.error(e, line); }
      }
    }
  } catch (e) {
    if (mine()) place(notice("✕", "請求失敗：" + e.message, true));
  } finally {
    clearInterval(tick);
    if (mine() && S.busy) {
      clearInterval(tick); live.remove(); S.live = null;
      // 連接中斷：排隊中的補充放回輸入框
      const texts = [...qbox.querySelectorAll(".msg-user.queued")].map((el) => el._text).filter(Boolean);
      qbox.remove();
      if (texts.length) restoreComposer(texts.join("\n\n"));
      setBusy(false);
    }
  }
}
function notice(ic, text, err) { return h("div", "notice" + (err ? " err" : ""), `<span class="ic">${ic}</span><span>${esc(text)}</span>`); }

/* ---------- 任務進行中的補充 ---------- */
function bubbleContent(text, images) {
  return images && images.length ? [...images.map((i) => ({ type: "image", data: i.data, url: i.url, name: i.name })), { type: "text", text }] : text;
}
function queuedBubble(qid, text, images, now) {
  const el = userBubble(bubbleContent(text, images));
  el.classList.add("queued");
  el._text = text;
  const bar = h("div", "q-bar",
    `<span class="q-state"></span>` +
    `<button class="q-btn" data-a="edit" title="取回輸入框修改"><svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg></button>` +
    `<button class="q-btn" data-a="cancel" title="取消這條補充"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg></button>` +
    `<button class="q-now" data-a="now" title="中止模型正在生成的這一步，馬上帶上這條補充重新開始">立即傳送</button>`);
  el.appendChild(bar);
  const setState = (n) => {
    el.classList.toggle("now", n);
    bar.querySelector(".q-state").textContent = n ? "立即插入中…" : "排隊中 · 模型下一步會看到";
    bar.querySelector(".q-now").classList.toggle("hidden", n);
  };
  setState(now);
  bar.onclick = async (e) => {
    const b = e.target.closest("button"); if (!b || !S.cur) return;
    const a = b.dataset.a;
    try {
      await api(`/api/sessions/${S.cur.id}/inject/${qid}`, { method: "POST", body: { action: a === "now" ? "now" : "cancel" } });
    } catch (err) { toast("這條補充已經插入對話了"); return; }
    if (a === "now") setState(true);
    else { el.remove(); if (a === "edit") { restoreComposer(text, images); $("#input").focus(); } }
  };
  return el;
}
function markInjected(el, now) {
  el.classList.remove("queued", "now");
  el.classList.add("injected");
  const bar = el.querySelector(".q-bar"); if (bar) bar.remove();
  if (!el.querySelector(".inj-tag")) el.insertBefore(h("div", "inj-tag", now ? "優先補充 · 已立即插入" : "任務進行中的補充"), el.firstChild);
}

function setBusy(b) {
  S.busy = b;
  $("#btnStop").classList.toggle("hidden", !b);
  $("#input").placeholder = b ? "補充說明…（Enter 排隊，模型下一步會看到；Ctrl+Enter 立即傳送）"
    : "給 Horizon 發送消息（Enter 發送，Shift+Enter 換行，可貼上 / 拖入圖片和文件）";
  updateSendState();
}
function updateSendState() {
  const has = composerHasContent();
  const btn = $("#btnSend");
  btn.disabled = !has;
  // 運行中：輸入了內容才顯示發送（補充），否則只顯示停止
  btn.classList.toggle("hidden", S.busy && !has);
  btn.title = S.busy ? "補充（排隊，模型下一步會看到；Ctrl+Enter 立即傳送）" : "發送";
}

/* ================= 上下文 / 記憶面板 ================= */
function updateContext(st) {
  if (!st) {
    $("#ctxPct").textContent = "已使用 0%"; $("#ctxNum").textContent = "";
    $("#ctxBar").innerHTML = ""; $("#ctxList").innerHTML = "";
    $("#ctxNote").textContent = "發送第一條消息後顯示本輪上下文組成。";
    ["#tierL1", "#tierL2", "#tierL3", "#metaCtx", "#envMemVal"].forEach((s) => ($(s).textContent = "—"));
    return;
  }
  const limit = st.l1_limit || 1;
  const used = st.used || 0;
  $("#ctxPct").textContent = `已使用 ${Math.round((100 * used) / limit)}%`;
  $("#ctxNum").textContent = `${fmt(used)} / ${fmt(limit)}`;
  const bar = $("#ctxBar"); bar.innerHTML = "";
  for (const p of st.parts) { if (!p.tokens || p.key === "reserve") continue; const i = h("i"); i.style.width = (100 * p.tokens) / limit + "%"; i.style.background = COLORS[p.key]; i.title = `${p.label} ${fmt(p.tokens)}`; bar.appendChild(i); }
  $("#ctxList").innerHTML = st.parts.map((p) => `<div class="ctx-item"><span class="sw" style="background:${COLORS[p.key]}"></span>${esc(p.label)}<span class="v">${fmt(p.tokens)}</span></div>`).join("");
  const room = Math.max(0, st.history_budget - st.history_tokens);
  $("#ctxNote").textContent = `歷史預算 ${fmt(st.history_budget)}，剩 ${fmt(room)}。超過 ${Math.round((S.status?.budget?.compact_trigger || 0.85) * 100)}% 時 Harness 會自動把最舊輪次壓縮進 L2。` + (st.n_ctx ? ` 服務端窗口 ${fmt(st.n_ctx)}。` : "");
  $("#tierL1").textContent = `${fmt(used)} / ${fmt(limit)}`;
  $("#metaCtx").textContent = `${fmt(used)} / ${fmt(limit)}`;
  if (st.tiers) {
    $("#tierL2").textContent = `${st.tiers.L2.count} 條 · ${fmt(st.tiers.L2.tokens)}`;
    $("#tierL2sub").textContent = `階段摘要 · 歸檔原文 · 工具輸出${st.tiers.L2.archived_messages ? ` · 已歸檔 ${st.tiers.L2.archived_messages} 條消息` : ""}`;
    $("#tierL3").textContent = `${st.tiers.L3.count} 條 · ${fmt(st.tiers.L3.tokens)}`;
    $("#envMemVal").textContent = `L2 ${st.tiers.L2.count} · L3 ${st.tiers.L3.count}`;
  }
}
async function refreshContext() {
  if (!S.cur) return;
  try { updateContext(await api(`/api/sessions/${S.cur.id}/context`)); } catch (e) { console.warn(e); }
}
async function loadMemories() {
  if (!S.cur) return;
  const q = $("#memSearch").value.trim();
  const rows = await api(`/api/memories?session=${S.cur.id}&q=${encodeURIComponent(q)}`).catch(() => []);
  const box = $("#memList"); box.innerHTML = "";
  if (!rows.length) { box.appendChild(h("div", "ctx-note", q ? "沒有匹配的記憶" : "還沒有記憶。模型用 memory_write 寫入，或對話被壓縮時自動產生。")); return; }
  for (const m of rows.slice(0, 80)) {
    const el = h("div", "mem", `<div class="mem-top"><span class="badge ${m.tier}">${m.tier}</span><span class="t">${esc(m.title || "(無標題)")}</span><button class="pin ${m.pinned ? "on" : ""}" title="${m.pinned ? "解除鎖定" : "鎖定到 L1"}">📌</button></div><div class="mem-sub">#${m.id} · ${esc(m.kind)} · ${fmt(m.tokens)} tokens · ${esc(m.content.slice(0, 60))}</div>`);
    el.onclick = async (e) => {
      if (e.target.closest(".pin")) { await api(`/api/memories/${m.id}/pin`, { method: "POST", body: { pinned: !m.pinned } }); loadMemories(); refreshContext(); return; }
      showMemory(m.id);
    };
    box.appendChild(el);
  }
}
async function showMemory(id) {
  const m = await api(`/api/memories/${id}`);
  const body = `<div class="meta-line">#${m.id} · ${m.tier} · ${esc(m.kind)} · ${fmt(m.tokens)} tokens · ${new Date(m.created * 1000).toLocaleString()}${m.tags ? " · " + esc(m.tags) : ""}</div><div class="md">${md(m.content)}</div><div class="actions"><button class="btn danger" id="memDel">刪除</button><button class="btn" id="memPin">${m.pinned ? "解除鎖定" : "鎖定到 L1"}</button></div>`;
  openModal(m.title || "記憶", body);
  $("#memDel").onclick = async () => { if (confirm(`刪除記憶 #${m.id}？`)) { await api(`/api/memories/${m.id}`, { method: "DELETE" }); closeModal(); loadMemories(); refreshContext(); } };
  $("#memPin").onclick = async () => { await api(`/api/memories/${m.id}/pin`, { method: "POST", body: { pinned: !m.pinned } }); closeModal(); loadMemories(); refreshContext(); };
}
function addMemoryDialog() {
  openModal("新增記憶", `<div class="form"><input id="fmTitle" placeholder="標題"><select id="fmTier"><option value="L3">L3 長期記憶（跨專案）</option><option value="L2">L2 專案記憶（僅本專案）</option></select><textarea id="fmContent" placeholder="內容：寫成脫離上下文也能看懂的一段話"></textarea><input id="fmTags" placeholder="標籤，逗號分隔（可選）"><label><input type="checkbox" id="fmPin"> 鎖定到 L1</label><div class="actions"><button class="btn primary" id="fmSave">保存</button></div></div>`);
  $("#fmSave").onclick = async () => {
    const content = $("#fmContent").value.trim(); if (!content) return;
    await api("/api/memories", { method: "POST", body: { session: S.cur?.id, title: $("#fmTitle").value.trim(), tier: $("#fmTier").value, content, tags: $("#fmTags").value, pinned: $("#fmPin").checked } });
    closeModal(); loadMemories(); refreshContext();
  };
}

/* ================= 狀態 ================= */
async function pollStatus() {
  let st;
  try { st = await api("/api/status"); } catch { $("#footSub").textContent = "Harness 未連接"; $("#footDot").className = "dot err"; return; }
  S.status = st;
  const sv = st.server.status;
  const state = sv === "ready" ? "ok" : sv === "loading" || (st.managed && sv === "offline") ? "loading" : "err";
  const label = { ok: "運行中", loading: "載入中…", err: st.exit_code != null ? `已退出（${st.exit_code}）` : "未啟動" }[state];
  $("#footDot").className = "dot " + state;
  $("#footModel").textContent = (st.model || "Qwen4-35B-A3B").replace(/-0000\d-of-0000\d\.gguf$|\.gguf$/, "");
  $("#metaModel").textContent = $("#footModel").textContent;
  $("#footSub").textContent = label + (st.n_ctx ? ` · ${fmt(st.n_ctx)} 上下文` : "");
  const canStop = st.managed || st.server.ok;
  $("#btnRuntime").textContent = canStop ? "停止" : "啟動";
  $("#btnRuntime").dataset.mode = canStop ? "stop" : "start";
  const pill = $("#envServer"); pill.textContent = label; pill.className = "pill " + state;
  $("#envModel").textContent = $("#footModel").textContent;
  $("#envCtx").textContent = st.n_ctx ? fmt(st.n_ctx) : `${fmt(st.ctx_cfg)}（設定）`;
  $("#envMtp").textContent = st.mtp ? "開" : "關";
  const v = st.vision || {};
  $("#envVision").textContent = !v.enabled ? "關" : v.loaded ? (v.mode === "on_demand" ? `已載入 · ${Math.ceil(v.idle_left / 60)} 分後卸載` : "已載入") : "按需 · 在 SSD";
  $("#envEmbed").textContent = st.embedding.enabled ? (st.embedding.ready ? "EmbeddingGemma" : st.embedding.error ? "失敗" : "載入中") : "全文檢索";
  const t = st.timings;
  $("#envSpeed").textContent = t && t.predicted_per_second ? `${t.predicted_per_second.toFixed(1)} t/s` + (t.draft_n ? ` · MTP ${Math.round((100 * t.draft_n_accepted) / t.draft_n)}%` : "") : "—";
  renderThermal(st.thermal);
  renderProfile(st);
  if (S.cloud && S.cloud.mode !== st.cloud_mode) loadCloud();
  if (S.firstStatus) {
    S.firstStatus = false;
    renderFolderUI();
    $("#selEffort").value = st.generation.reasoning_effort || "high";
  }
  if (st.setup_needed && !S.setupShown) openSetup(true);
  renderSessionsIfRunningChanged(st.running_session);
  // 頁面沒有跟著任何一輪（例如連線斷了、別的視窗發起的）：正在看的會話在跑就接上，其他會話跑完就解除忙碌
  if (!S.streamAbort && !S.reattaching) {
    if (S.cur && st.running_session === S.cur.id) {
      S.reattaching = true;
      openSession(S.cur.id).finally(() => { S.reattaching = false; });
    } else if (S.busy !== !!st.busy) setBusy(!!st.busy);
  }
}
/* 上下文方案：只在選項或目前值變了才重建，避免每 3 秒輪詢把打開的下拉選單關掉 */
const profileKey = (p) => `${p.ctx_size}/${p.ubatch_size}`;
function renderProfile(st) {
  const p = st.profile;
  if (!p) return;
  const sel = $("#selProfile"), opts = p.options || [];
  const sig = opts.map(profileKey).join(",") + "|" + profileKey(p) + "|" + st.budget.l1_tokens;
  if (sel.dataset.sig === sig) return;
  sel.dataset.sig = sig;
  const full = Math.max(...opts.map((o) => o.ubatch_size));
  const shortest = Math.min(...opts.map((o) => o.ctx_size)), longest = Math.max(...opts.map((o) => o.ctx_size));
  sel.innerHTML = opts.map((o) => {
    const small = o.ubatch_size < full;
    const tag = small ? " · 小批次" : o.ctx_size === longest ? "（最長）" : o.ctx_size === shortest ? "（最快）" : "";
    return `<option value="${profileKey(o)}">${Math.round(o.ctx_size / 1024)}K${tag}</option>`;
  }).join("");
  sel.value = profileKey(p);
  // L1 預算不能超過上下文；切換方案後後端會改 l1_tokens，這裏同步
  for (const o of $("#selBudget").options) o.disabled = +o.value > p.ctx_size;
  $("#selBudget").value = String(st.budget.l1_tokens);
}
async function changeProfile(e) {
  const sel = e.target, [ctx, ub] = sel.value.split("/").map(Number), back = () => { sel.dataset.sig = ""; pollStatus(); };
  if (S.busy) { toast("模型正在處理任務，等這一輪結束再切換"); return back(); }
  const running = S.status && (S.status.managed || S.status.server.ok);
  if (running && !confirm(`切換到 ${sel.selectedOptions[0].text} 會重啟模型（約 20 秒），目前的 KV 快取不會保留。繼續？`)) return back();
  try {
    const r = await api("/api/runtime/profile", { method: "POST", body: { ctx_size: ctx, ubatch_size: ub } });
    toast((r.restarted ? "正在用新設定重啟模型：" : "已切換上下文：") + sel.selectedOptions[0].text, 4000);
    refreshContext();
  } catch (err) { toast(err.message, 5000); }
  back();
}

let _lastRunning = null;
function renderSessionsIfRunningChanged(r) { if (r !== _lastRunning) { _lastRunning = r; renderSessions(); } }

/* ================= 硬體與模型設定（首次啟動會自動打開） ================= */
async function openSetup(auto, refresh) {
  let d;
  try { d = await api("/api/setup" + (refresh ? "?refresh=1" : "")); } catch (e) { return toast(e.message); }
  S.setupShown = true;
  // 這頁有很多拼接出來的句子，介面翻譯（整句對照）接不住，所以英文直接在這裏給
  const en = window.I18N && I18N.lang === "en", t = (zh, e) => (en ? e : zh);
  const hw = d.hardware, cpu = hw.cpu || {}, rec = d.recommend, r = rec.runtime, cur = d.current;
  const cores = cpu.p_cores ? t(`${cpu.p_cores} 個 P 核 + ${cpu.e_cores} 個 E 核`, `${cpu.p_cores} P-cores + ${cpu.e_cores} E-cores`) : t(`${cpu.physical} 核 / ${cpu.logical} 線程`, `${cpu.physical} cores / ${cpu.logical} threads`);
  const gpus = (hw.gpus || []).map((g) => esc(g.name) + (g.integrated ? t("（內顯）", " (integrated)") : g.vram_gb ? ` · ${g.vram_gb} GB` : "")).join("<br>") || t("沒有偵測到顯示卡", "No graphics card detected");
  const uniq = (xs) => [...new Set(xs.filter(Boolean))];
  const servers = uniq([cur.llama_server, ...d.servers]);
  const models = uniq([cur.model, ...d.models.map((m) => m.path)]);
  const opts = (xs, sel) => xs.map((x) => `<option ${x === sel ? "selected" : ""}>${esc(x)}</option>`).join("");
  const known = d.regions.some(([c]) => c === cur.region);
  const dl = d.download;
  const norm = (p) => (p || "").replace(/\//g, "\\").toLowerCase();
  const models2 = models.filter((m, i) => models.findIndex((x) => norm(x) === norm(m)) === i);
  models.length = 0; models.push(...models2);
  openModal("硬體與模型設定", `<div class="settings">
    ${auto ? `<div class="note">第一次使用：確認下面四項，Horizon 會按你的硬體為 Qwen4-35B-A3B 調好參數，然後啟動模型。</div>` : ""}
    ${d.problems.length ? `<div class="warnbox">還需要：${d.problems.map(esc).join("、")}</div>` : ""}
    <h4>1. 硬體</h4>
    <div class="pcard"><div class="note">CPU${t("：", ": ")}${esc(cpu.name || "?")}${t(`（${esc(cores)}，${esc(hw.arch)}）`, ` (${esc(cores)}, ${esc(hw.arch)})`)}<br>${t("記憶體：", "RAM: ")}${hw.ram_gb} GB<br>${t("顯示卡：", "GPU: ")}${gpus}</div>
      <div class="note" style="margin-top:6px">${t("推薦：", "Recommended: ")}<b>${esc(d.backends[rec.backend])}</b> · ${t(`上下文 ${r.ctx_size / 1024}K · ${r.threads} 線程 · 批次 ${r.batch_size} · 提示快取 ${r.cache_ram} MiB`, `context ${r.ctx_size / 1024}K · ${r.threads} threads · batch ${r.batch_size} · prompt cache ${r.cache_ram} MiB`)}</div>
      ${rec.warnings.map((w) => `<div class="warnbox" style="margin-top:6px">${esc(w)}</div>`).join("")}
      <div class="row2"><button class="btn" id="suRescan">重新偵測</button></div></div>
    <h4>2. 推理引擎（llama.cpp）</h4>
    <div class="row2"><select id="suServer" style="flex:1;min-width:240px">${servers.length ? opts(servers, cur.llama_server) : `<option value="">（還沒有）</option>`}</select><button class="btn" id="suPickServer">瀏覽…</button></div>
    <div class="row2"><select id="suBackend">${rec.backends.map((b) => `<option value="${b}">${esc(d.backends[b])}</option>`).join("")}</select><button class="btn" id="suFetch">下載官方構建</button><span class="note" id="suJob"></span></div>
    <div class="note">從 GitHub 的 ggml-org/llama.cpp 下載最新的官方 Release，按 GitHub 提供的 SHA256 校驗後解壓到安裝目錄的 runtime\\llama.cpp。</div>
    <h4>3. 模型（Qwen4-35B-A3B GGUF）</h4>
    <div class="row2"><select id="suModel" style="flex:1;min-width:240px">${models.length ? opts(models, cur.model) : `<option value="">（沒有在常見位置找到）</option>`}</select><button class="btn" id="suPickModel">瀏覽…</button></div>
    <div class="note" id="suModelInfo"></div>
    ${cur.target_model === false ? `<div class="warnbox">${t("這個檔案的檔頭顯示它不是 Qwen4-35B-A3B。Horizon Agents 只針對這個模型適配（思考開關、對話模板、預算參數），其他模型可能無法正常工作。", "This file's header says it is not Qwen4-35B-A3B. Horizon Agents is tuned for that model only (thinking switch, chat template, budgets); other models may not work.")}</div>` : ""}
    <details class="pcard" id="suDl" ${models.length ? "" : "open"}><summary><b>${t("下載模型", "Download the model")}</b> <span class="note">${t(`推薦：${esc(dl.repo)} 的 Q4_K + 視覺 mmproj，約 31GB，可續傳、逐檔 SHA256 校驗`, `recommended: Q4_K + vision mmproj from ${esc(dl.repo)}, about 31GB, resumable, SHA256-checked per file`)}</span></summary>
      <div class="row2"><span class="note" style="width:64px">${t("來源", "Source")}</span><select id="dlSource">${Object.entries(dl.sources).map(([k, v]) => `<option value="${k}" ${k === dl.source ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>
        <span class="note">${t("中國大陸建議用 ModelScope", "ModelScope is faster in Mainland China")}</span></div>
      <div class="row2"><span class="note" style="width:64px">${t("倉庫", "Repo")}</span><select id="dlRepo" style="flex:1;min-width:240px"><option value="${esc(dl.repo)}">${esc(dl.repo)} ${t("（llama.cpp 官方，推薦）", "(llama.cpp official, recommended)")}</option></select><button class="btn" id="dlSearch">${t("搜尋其他倉庫", "Find other repos")}</button></div>
      <div class="row2"><span class="note" style="width:64px">${t("版本", "Quant")}</span><select id="dlQuant" style="min-width:240px"><option>${t("讀取中…", "Loading…")}</option></select>
        <label class="inline"><input type="checkbox" id="dlMmproj" checked> ${t("視覺 mmproj（看圖用）", "vision mmproj (images)")}</label>
        <label class="inline"><input type="checkbox" id="dlMtp"> ${t("MTP 草稿模型（可選）", "MTP draft model (optional)")}</label></div>
      <div class="row2"><span class="note" style="width:64px">${t("存放位置", "Save to")}</span><input type="text" id="dlDest" value="${esc(dl.dest)}" style="flex:1;min-width:240px"><button class="btn" id="dlPickDest">${t("瀏覽…", "Browse…")}</button></div>
      <div class="note" id="dlPlan"></div>
      <div class="row2"><button class="btn primary" id="dlStart">${t("開始下載", "Start download")}</button><button class="btn" id="dlCancel" style="display:none">${t("暫停", "Pause")}</button><span class="note" id="dlStatus"></span></div>
      <div class="tbar" style="height:6px;border-radius:3px;background:var(--border);overflow:hidden"><div id="dlBar" style="height:100%;width:0;background:var(--accent, #d97757)"></div></div>
    </details>
    <h4>4. 所在地區</h4>
    <div class="row2"><select id="suRegion"><option value="">請選擇…</option>${d.regions.map(([c, zh, e]) => `<option value="${c}" ${c === cur.region ? "selected" : ""}>${esc(t(zh, e))} (${c})</option>`).join("")}<option value="OTHER" ${cur.region && !known ? "selected" : ""}>其他</option></select>
      <input type="text" id="suRegionOther" maxlength="2" placeholder="兩位代碼" value="${cur.region && !known ? esc(cur.region) : ""}" style="width:90px;text-transform:uppercase"></div>
    <div class="note">用於雲端顧問的地區策略；只保存在本機的 config.json。</div>
    <div class="row2"><label class="inline"><input type="checkbox" id="suTune" ${auto || !cur.model ? "checked" : ""}> 按硬體重新推算上下文、線程、批次和提示快取（會覆蓋手動調整）</label></div>
    <div class="actions"><button class="btn primary" id="suApply">保存並啟動模型</button></div>
  </div>`);
  const addOpt = (sel, path) => { const s = $(sel); if (![...s.options].some((o) => o.value === path)) s.prepend(new Option(path, path)); s.value = path; };
  $("#suRescan").onclick = () => openSetup(auto, true);
  $("#suPickServer").onclick = async () => { const x = await api("/api/setup/pick", { method: "POST", body: { kind: "server" } }); if (x.path) addOpt("#suServer", x.path); };
  $("#suPickModel").onclick = async () => { const x = await api("/api/setup/pick", { method: "POST", body: { kind: "model" } }); if (x.path) { addOpt("#suModel", x.path); modelInfo(); } };
  // 選中的模型：檔頭辨認結果、大小、同資料夾有沒有 mmproj / MTP
  const modelInfo = () => {
    const m = d.models.find((x) => norm(x.path) === norm($("#suModel").value));
    $("#suModelInfo").textContent = m ? t(`已用檔頭確認是 ${m.name} · ${m.gb} GB · 視覺 mmproj ${m.mmproj ? "✓" : "✗（看不了圖）"} · MTP ${m.mtp ? "✓" : "—"}`,
      `Header confirms ${m.name} · ${m.gb} GB · vision mmproj ${m.mmproj ? "✓" : "✗ (no images)"} · MTP ${m.mtp ? "✓" : "—"}`)
      : $("#suModel").value ? t("分卷模型選第一個（-00001-of-）；同一資料夾裏的 mmproj 和 MTP 會自動帶上。", "For split models pick the first part (-00001-of-); mmproj and MTP files in the same folder are picked up automatically.")
      : t("在常見位置和各個磁碟（往下 3 層）都沒有找到。可以按「瀏覽…」手動選，或在下面直接下載。", "Not found in the usual places or on your drives (3 levels deep). Browse for it, or download it below.");
  };
  $("#suModel").onchange = modelInfo;
  modelInfo();

  // ---- 下載模型 ----
  const gb = (x) => (x / 2 ** 30).toFixed(1);
  const setJob = (j) => {
    const run = j.running;
    $("#dlStart").style.display = run ? "none" : "";
    $("#dlCancel").style.display = run ? "" : "none";
    const pct = j.total ? (100 * j.done) / j.total : 0;
    $("#dlBar").style.width = pct.toFixed(1) + "%";
    const eta = j.eta ? (j.eta > 3600 ? t(`剩約 ${(j.eta / 3600).toFixed(1)} 小時`, `about ${(j.eta / 3600).toFixed(1)} h left`) : t(`剩約 ${Math.ceil(j.eta / 60)} 分鐘`, `about ${Math.ceil(j.eta / 60)} min left`)) : "";
    $("#dlStatus").textContent = j.phase === "error" ? t("失敗：", "Failed: ") + j.error
      : j.phase === "done" ? t("下載完成，已校驗並填入設定", "Done, verified and selected")
      : j.phase === "cancelled" ? t("已暫停，再按「開始下載」會從斷點繼續", "Paused; Start resumes where it stopped")
      : run ? `${pct.toFixed(1)}% · ${gb(j.done)} / ${gb(j.total)} GB` + (j.speed ? ` · ${(j.speed / 2 ** 20).toFixed(1)} MB/s` : "") + (eta ? " · " + eta : "") + (j.file ? " · " + j.file : "") : "";
    if (j.phase === "done" && j.result) { addOpt("#suModel", j.result); $("#suTune").checked = true; modelInfo(); }
  };
  const poll = async () => {
    const j = await api("/api/setup/models/job").catch(() => null);
    if (!j || !$("#dlStatus")) return;
    setJob(j);
    if (j.running) setTimeout(poll, 1000);
  };
  const loadPlan = async (keepQuant) => {
    const q = new URLSearchParams({ source: $("#dlSource").value, repo: $("#dlRepo").value, dest: $("#dlDest").value,
      mmproj: $("#dlMmproj").checked ? "1" : "0", mtp: $("#dlMtp").checked ? "1" : "0" });
    if (keepQuant && $("#dlQuant").value) q.set("quant", $("#dlQuant").value);
    $("#dlPlan").textContent = t("讀取檔案清單…", "Reading the file list…");
    try {
      const p = await api("/api/setup/models/plan?" + q);
      $("#dlQuant").innerHTML = p.quants.map((x) => `<option value="${esc(x.quant)}" ${x.quant === p.quant ? "selected" : ""}>${esc([x.quant, ...x.aliases].join(" = "))} · ${x.gb} GB${x.quant === p.recommended ? t("（推薦）", " (recommended)") : ""}${x.fits ? "" : t("（記憶體不夠）", " (too big)")}</option>`).join("");
      $("#dlMmproj").disabled = !p.has_mmproj; $("#dlMtp").disabled = !p.has_mtp;
      const room = p.free_gb != null ? (p.free_gb < p.total_gb + 1 ? t(`⚠ 磁碟只剩 ${p.free_gb} GB，不夠`, `⚠ only ${p.free_gb} GB free, not enough`) : t(`磁碟可用 ${p.free_gb} GB`, `${p.free_gb} GB free`)) : "";
      $("#dlPlan").innerHTML = `${t("要下載", "Will download")} ${p.files.length} ${t("個檔案，共", "files,")} <b>${p.total_gb} GB</b> · ${room} · <a href="${esc(p.page)}" target="_blank" rel="noopener">${t("在瀏覽器打開倉庫頁", "Open the repo page")}</a><br>`
        + p.files.map((f) => `${esc(f.path)}（${f.gb} GB）`).join("<br>")
        + p.warnings.map((w) => `<div class="warnbox" style="margin-top:6px">${esc(w)}</div>`).join("")
        + ($("#dlRepo").selectedOptions[0]?.dataset.trusted === "0" ? `<div class="warnbox" style="margin-top:6px">${t("這個倉庫不是 llama.cpp 官方或知名量化者發佈的，可能是去審查、蒸餾或合併過的改版，行為和官方模型不同。", "This repo is not from llama.cpp or a well-known quantizer; it may be an uncensored, distilled or merged variant that behaves differently from the official model.")}</div>` : "");
    } catch (e) { $("#dlPlan").textContent = t("讀不到檔案清單：", "Could not read the file list: ") + e.message; }
  };
  $("#dlSource").onchange = () => loadPlan(false);
  $("#dlRepo").onchange = () => { $("#dlDest").value = $("#dlDest").value.replace(/[^\\/]+$/, $("#dlRepo").value.split("/")[1]); loadPlan(false); };
  $("#dlQuant").onchange = () => loadPlan(true);
  $("#dlMmproj").onchange = $("#dlMtp").onchange = () => loadPlan(true);
  $("#dlDest").onchange = () => loadPlan(true);
  $("#dlPickDest").onclick = async () => { const x = await api("/api/setup/pick", { method: "POST", body: { kind: "folder", initial: $("#dlDest").value } }); if (x.path) { $("#dlDest").value = x.path; loadPlan(true); } };
  $("#dlSearch").onclick = async () => {
    $("#dlSearch").disabled = true;
    try {
      const r = await api("/api/setup/models/search?source=" + $("#dlSource").value);
      const cur = $("#dlRepo").value;
      $("#dlRepo").innerHTML = r.repos.map((x) => `<option value="${esc(x.repo)}" data-trusted="${x.trusted ? 1 : 0}">${esc(x.repo)}${x.repo === dl.repo ? t("（llama.cpp 官方，推薦）", " (llama.cpp official, recommended)") : x.trusted ? "" : t("（非官方改版）", " (unofficial variant)")}${x.downloads ? " · " + fmt(x.downloads) + t(" 次下載", " downloads") : ""}</option>`).join("");
      $("#dlRepo").value = cur;
    } catch (e) { toast(e.message); }
    $("#dlSearch").disabled = false;
  };
  $("#dlStart").onclick = async () => {
    await api("/api/setup/models/download", { method: "POST", body: { source: $("#dlSource").value, repo: $("#dlRepo").value, quant: $("#dlQuant").value,
      mmproj: $("#dlMmproj").checked, mtp: $("#dlMtp").checked, dest: $("#dlDest").value } });
    poll();
  };
  $("#dlCancel").onclick = () => api("/api/setup/models/cancel", { method: "POST" });
  $("#suDl").addEventListener("toggle", () => { if ($("#suDl").open && !$("#dlQuant").dataset.loaded) { $("#dlQuant").dataset.loaded = 1; loadPlan(false); } });
  if ($("#suDl").open) { $("#dlQuant").dataset.loaded = 1; loadPlan(false); }
  setJob(dl.job);
  if (dl.job.running) poll();
  $("#suFetch").onclick = async () => {
    $("#suFetch").disabled = true;
    await api("/api/setup/fetch-llama", { method: "POST", body: { backend: $("#suBackend").value } });
    const tick = async () => {
      const j = await api("/api/setup/job").catch(() => null);
      const el = $("#suJob"); if (!j || !el) return;
      el.textContent = j.error ? "失敗：" + j.error : j.msg;
      if (j.running) return setTimeout(tick, 800);
      $("#suFetch").disabled = false;
      if (j.result) addOpt("#suServer", j.result);
    };
    tick();
  };
  $("#suApply").onclick = async () => {
    const reg = $("#suRegion").value === "OTHER" ? $("#suRegionOther").value.trim().toUpperCase() : $("#suRegion").value;
    if (!reg) return toast("請選擇所在地區");
    $("#suApply").disabled = true;
    try {
      const x = await api("/api/setup/apply", { method: "POST", body: { llama_server: $("#suServer").value || null, model: $("#suModel").value || null, region: reg, tune: $("#suTune").checked, restart: true } });
      if (x.problems.length) { toast("還需要：" + x.problems.join("、"), 5000); openSetup(auto); return; }
      toast(x.restarted ? "已保存，模型重新載入中…" : "已保存");
      closeModal();
      pollStatus();
    } catch (e) { toast(e.message); $("#suApply").disabled = false; }
  };
}

/* ================= 彈窗 / 日誌 / 調試 ================= */
function openModal(title, html) { $("#modalTitle").textContent = title; $("#modalBody").innerHTML = html; $("#modal").classList.remove("hidden"); }
function closeModal() { $("#modal").classList.add("hidden"); $("#modal .modal-card").classList.remove("wide"); clearInterval(S.logTimer); }
async function showLog() {
  const load = async () => {
    const [{ log }, args] = await Promise.all([api("/api/runtime/log?n=200"), api("/api/runtime/args")]);
    const pre = $("#logPre"); if (!pre) return;
    const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
    pre.textContent = log || "（還沒有日誌：點左下角「啟動」）";
    $("#logArgs").textContent = args.args ? args.args.join(" ") : args.error;
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  };
  openModal("llama-server", `<div class="lbl meta-line">啟動命令</div><pre id="logArgs" style="margin-bottom:12px"></pre><div class="meta-line">日誌（每 2 秒刷新）</div><pre id="logPre" style="max-height:52vh;overflow:auto"></pre>`);
  await load();
  S.logTimer = setInterval(load, 2000);
}
async function showDebug() {
  if (!S.cur) return;
  const d = await api(`/api/sessions/${S.cur.id}/debug`);
  if (!d.steps || !d.steps.length) { openModal("調試：上下文組裝", '<div class="ctx-note">本會話還沒有請求記錄（服務重啟後會清空）。發一條消息再來看。</div>'); return; }
  const tabs = d.steps.map((s, i) => `<button class="btn ${i === d.steps.length - 1 ? "primary" : ""}" data-i="${i}">第 ${s.turn} 輪 · 步驟 ${s.step}</button>`).join(" ");
  openModal("調試：發給模型的實際內容", `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px">${tabs}</div><div id="dbgBody"></div>`);
  const show = (i) => {
    const s = d.steps[i];
    $("#modalBody").querySelectorAll("[data-i]").forEach((b) => b.classList.toggle("primary", +b.dataset.i === i));
    const msgs = s.messages.map((m, k) => `<details${k >= s.messages.length - 3 ? " open" : ""}><summary class="meta-line" style="cursor:pointer;margin:6px 0">[${k}] <b>${esc(m.role)}</b>${m.tool_calls ? " · tool_calls" : ""}${m.reasoning_content ? " · 含思考" : ""} · ${m._chars} 字</summary><pre>${esc(typeof m.content === "string" ? m.content : JSON.stringify(m.content, null, 1))}${m.tool_calls ? "\n\n" + esc(JSON.stringify(m.tool_calls, null, 1)) : ""}</pre></details>`).join("");
    $("#dbgBody").innerHTML = `<div class="meta-line">${new Date(s.at * 1000).toLocaleTimeString()} · L1 ${fmt(s.stats.used)} / ${fmt(s.stats.l1_limit)} · max_tokens ${s.params.max_tokens} · 參數 ${esc(JSON.stringify(s.params))}</div>
      <div class="meta-line">${s.stats.parts.map((p) => `${esc(p.label)} ${fmt(p.tokens)}`).join(" · ")}</div>
      ${s.timings ? `<div class="meta-line">計時 ${esc(JSON.stringify(s.timings))}</div>` : ""}
      <div class="actions" style="justify-content:flex-start;margin:6px 0 10px"><button class="btn" id="dbgRender">渲染完整 Prompt（chat template 套用後）</button></div>
      <pre id="dbgPrompt" class="hidden" style="max-height:40vh;overflow:auto;margin-bottom:12px"></pre>${msgs}`;
    $("#dbgRender").onclick = async () => {
      const pre = $("#dbgPrompt"); pre.classList.remove("hidden"); pre.textContent = "渲染中…";
      try { const r = await api(`/api/sessions/${S.cur.id}/debug/prompt`, { method: "POST", body: { index: i } }); pre.textContent = r.prompt; } catch (e) { pre.textContent = "失敗：" + e.message; }
    };
  };
  $("#modalBody").querySelectorAll("[data-i]").forEach((b) => (b.onclick = () => show(+b.dataset.i)));
  show(d.steps.length - 1);
}

/* ================= 標題選單 ================= */
function toggleTitleMenu(force) { $("#titleMenu").classList.toggle("hidden", force === undefined ? undefined : !force); }
async function titleAction(act) {
  toggleTitleMenu(false);
  if (!S.cur) return;
  if (act === "rename") { const t = prompt("新的會話名稱", S.cur.title); if (t) { await api(`/api/sessions/${S.cur.id}`, { method: "PATCH", body: { title: t } }); S.cur.title = t; $("#sessionTitle").textContent = t; loadSessions(); } }
  if (act === "reveal") { const f = curFolder(); if (f) api("/api/folders/reveal", { method: "POST", body: { path: f.path } }); }
  if (act === "newhere") { enterDraft(curFolder()); }
  if (act === "compact") { try { const r = await api(`/api/sessions/${S.cur.id}/compact`, { method: "POST", body: { turns: 1 } }); toast(r.msg || `已壓縮第 ${r.turns[0]} 輪，釋放 ${fmt(r.freed)} tokens`); openSession(S.cur.id); } catch (e) { toast(e.message); } }
  if (act === "delete") { if (confirm(`刪除會話「${S.cur.title}」？L3 長期記憶不受影響。`)) { const f = curFolder(); await api(`/api/sessions/${S.cur.id}`, { method: "DELETE" }); await loadSessions(); enterDraft(f); } }
}
function newSession() { return enterDraft(curFolder()); }

/* ================= 附件 ================= */
// 圖片走視覺輸入；其他文件（PDF、Word、Excel、PPT、txt…）上傳後由模型用 doc_read 讀
const IMG_RE = /\.(png|jpe?g|webp|bmp|gif)$/i;
function fmtSize(n) { return n >= 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB"; }
function fileIcon(name) {
  const e = (name.split(".").pop() || "").toLowerCase();
  const t = { pdf: "PDF", doc: "DOC", docx: "DOC", rtf: "DOC", xls: "XLS", xlsx: "XLS", xlsm: "XLS", csv: "CSV", ppt: "PPT", pptx: "PPT", md: "MD", txt: "TXT" }[e] || (e.slice(0, 4).toUpperCase() || "FILE");
  return `<span class="ficon ficon-${t.toLowerCase()}">${esc(t)}</span>`;
}
function addFiles(files) {
  for (const f of files) {
    const isImg = f.type.startsWith("image/") && (IMG_RE.test(f.name || "x.png") || !f.name);
    if (!isImg && f.size > 200e6) { toast(`${f.name} 超過 200 MB，無法上傳`, 4000); continue; }
    const rd = new FileReader();
    rd.onload = () => {
      if (isImg) S.images.push({ name: f.name || "貼上的圖片.png", data: rd.result });
      else S.files.push({ name: f.name, size: f.size, data: rd.result });
      renderAttach();
    };
    rd.readAsDataURL(f);
  }
}
function renderAttach() {
  const row = $("#attachRow"); row.innerHTML = "";
  row.classList.toggle("hidden", !S.images.length && !S.files.length);
  S.images.forEach((im, i) => { const a = h("div", "att", `<img src="${im.data}"><button>×</button>`); a.querySelector("button").onclick = () => { S.images.splice(i, 1); renderAttach(); }; row.appendChild(a); });
  S.files.forEach((f, i) => {
    const a = h("div", "att att-file", `${fileIcon(f.name)}<span class="fname" title="${esc(f.name)}">${esc(f.name)}</span><span class="fsize">${fmtSize(f.size)}</span><button>×</button>`);
    a.querySelector("button").onclick = () => { S.files.splice(i, 1); renderAttach(); };
    row.appendChild(a);
  });
  updateSendState();
}
function autosize() { const t = $("#input"); t.style.height = "auto"; if (t.value) t.style.height = Math.min(t.scrollHeight, 260) + "px"; updateSendState(); }

/* ================= 雲端協作 / 溫度 ================= */
const PROV_ORDER = ["anthropic", "openai", "codex"];
async function loadCloud() {
  try { S.cloud = await api("/api/cloud"); } catch { return; }
  renderCloudPanel();
}
function renderCloudPanel() {
  const c = S.cloud; if (!c) return;
  const pill = $("#cloudMode");
  pill.textContent = c.running ? "預檢中…" : c.mode === "hybrid" ? "混合運行" : "純本地";
  pill.className = "pill " + (c.mode === "hybrid" ? "ok" : "");
  const box = $("#cloudRows"); box.innerHTML = "";
  for (const n of PROV_ORDER) {
    const p = c.providers[n]; if (!p) continue;
    const cls = !p.enabled ? "off" : p.ready ? "ok" : "err";
    const why = !p.enabled ? "未啟用" : p.ready ? (p.model || "") : p.reason;
    const row = h("div", "cloud-row", `<span class="dot ${cls}"></span><span class="nm">${esc(p.label)}</span><span class="why" title="${esc(why)}">${esc(why)}</span>`);
    box.appendChild(row);
  }
  if (S.web) {
    const k = (S.web.keys && S.web.keys.deepseek) || {};
    const row = h("button", "cloud-row cloud-btn", `<span class="dot ${k.set ? "ok" : "off"}"></span><span class="nm">DeepSeek</span><span class="why">${k.set ? "網路搜尋" : "網路搜尋 · 未設定金鑰"}</span>`);
    row.title = "點擊設定 DeepSeek 金鑰";
    row.onclick = openCloudSettings;
    box.appendChild(row);
  }
  const net = c.network || {};
  if (net.egress && net.egress.loc) box.appendChild(h("div", "ctx-note", `網路出口地區 ${esc(net.egress.loc)} · 申報地區 ${esc(c.security.declared_region || "未填")}${c.at ? " · " + new Date(c.at * 1000).toLocaleTimeString() + " 預檢" : ""}`));
}
// 雲端協作裏的 DeepSeek（網路搜尋）一行：金鑰在「設定」裏填，這裏只顯示狀態
async function loadDeepSeek() {
  try { S.web = await api("/api/web"); } catch { return; }
  renderCloudPanel();
}
// 還沒有溫度感測元件（LibreHardwareMonitor）：點格子下載，下載完接著啟動感測器
let lhmFetching = false;
async function fetchLhm() {
  if (lhmFetching) return;
  lhmFetching = true;
  toast("正在下載溫度感測元件 LibreHardwareMonitor（約 7MB，SHA256 校驗）…", 4000);
  try {
    await api("/api/thermal/fetch-lhm", { method: "POST", body: {} });
    for (let i = 0; i < 600; i++) {
      await new Promise((r) => setTimeout(r, 1000));
      const t = (await api("/api/status")).thermal;
      renderThermal(t);
      if (!t.lhm_job.running) {
        if (t.lhm_job.error) toast("下載失敗：" + t.lhm_job.error, 5000);
        else { lhmFetching = false; return startSensors(); }
        break;
      }
    }
  } catch (e) {
    toast("下載失敗：" + e.message, 4000);
  } finally {
    lhmFetching = false;
  }
}
// 感測器沒在跑時（UAC 選了否、或重開太快被跳過），點溫度格子重新啟動它
let sensorsStarting = false;
async function startSensors() {
  if (sensorsStarting) return;
  sensorsStarting = true;
  toast("正在啟動溫度感測器，請在 UAC 視窗點「是」", 4000);
  try {
    const r = await api("/api/thermal/start-sensors", { method: "POST", body: {} });
    renderThermal(r.thermal);
    toast(r.ok ? "溫度感測器已啟動" : r.error, 3000);
  } catch (e) {
    toast("啟動失敗：" + e.message, 3000);
  } finally {
    sensorsStarting = false;
  }
}
function renderThermal(t) {
  if (!t) return;
  const box = $("#thermalBox"); box.innerHTML = "";
  const names = { cpu: "CPU", gpu: "GPU", ram: "記憶體", ssd: "SSD" };
  let missing = 0;
  for (const k of ["cpu", "gpu", "ram", "ssd"]) {
    const s = t.sensors[k];
    const v = s.value;
    if (v == null) missing++;
    const ratio = v == null ? 0 : Math.min(1, v / s.limit);
    const cls = v == null ? "" : v >= s.limit ? "hot" : v >= s.limit - 10 ? "warn" : "";
    // 讀不到時說明原因，並讓格子可以點：沒有感測元件 → 下載；感測器沒在跑 → 啟動；CPU / 記憶體缺驅動 → 打開 PawnIO 官方頁
    const noLhm = v == null && !t.lhm, needPawn = v == null && t.lhm && t.helper && (k === "cpu" || k === "ram");
    const why = t.lhm_job && t.lhm_job.running ? "下載元件中…" : noLhm ? "需下載感測元件" : !t.helper ? "需管理員權限" : needPawn ? "需 PawnIO 驅動" : "讀不到";
    const cell = h("div", "tcell " + cls, `<div class="k"><span>${names[k]}</span><span>${s.limit}°C</span></div>` +
      (v == null ? `<div class="v na">${why}</div>` : `<div class="v">${v.toFixed(0)}°C</div><div class="tbar"><i style="width:${ratio * 100}%"></i></div>`));
    cell.title = v == null ? (noLhm ? "點擊下載 LibreHardwareMonitor（MPL-2.0，約 7MB，從官方 GitHub 下載並校驗 SHA256）"
      : !t.helper ? "點擊啟動溫度感測器（會彈 UAC，選「是」）"
      : needPawn ? "CPU / 記憶體溫度需要 PawnIO 驅動（LibreHardwareMonitor 使用的簽名驅動）。點擊打開官方下載頁，安裝後重新打開 Horizon" : "這個感測器在你的電腦上讀不到") : `來源：${s.source}`;
    if (v == null && (noLhm || !t.helper || needPawn)) {
      cell.classList.add("fixable");
      cell.onclick = noLhm ? fetchLhm : !t.helper ? startSensors : () => window.open(t.pawnio_page, "_blank", "noopener");
    }
    box.appendChild(cell);
  }
  $("#thermalNote").textContent = !t.enabled ? "已關閉" : t.paused ? "降溫暫停中" : missing ? "" : "守護中";
}
async function openCloudSettings() {
  await loadCloud();
  const c = S.cloud;
  const sec = c.security || {};
  const pcards = PROV_ORDER.map((n) => {
    const p = c.providers[n];
    const models = (p.models || []).map((m) => `<option ${m === p.model ? "selected" : ""}>${esc(m)}</option>`).join("");
    const cred = p.credential || {};
    if (p.kind === "cli") {
      return `<div class="pcard" data-p="${n}">
      <div class="row2"><label class="inline"><input type="checkbox" class="pe" ${p.enabled ? "checked" : ""}> <b>${esc(p.label)}</b></label>
        <span class="note">${p.ready ? "✅ 可用" : "⛔ " + esc(p.reason || "")}</span></div>
      <div class="note">本機 Codex CLI，用你的 ChatGPT 訂閱登入，不需要 API Key，用量算在訂閱額度裏。每次請教都在「只回答」模式運行：不能執行命令、不能讀寫檔案、不能上網，會話不保存。${p.login ? "<br>登入狀態：" + esc(p.login) : ""}</div>
      ${p.sdk_hint ? `<div class="warnbox">${esc(p.sdk_hint)}</div>` : ""}
      <div class="row2"><span class="note" style="width:64px">模型</span><input type="text" class="pm" value="${esc(p.model && !p.model.startsWith("（") ? p.model : "")}" placeholder="留空 = 用 Codex 預設模型" style="flex:1"></div>
      <div class="row2 note">熔斷器：${esc(p.breaker.state)}${p.breaker.reason ? " · " + esc(p.breaker.reason) : ""} · 今日 ${p.breaker.today}/${p.breaker.per_day} 次 ${p.breaker.state !== "closed" ? `<button class="btn pr">重置熔斷</button>` : ""}</div>
    </div>`;
    }
    return `<div class="pcard" data-p="${n}">
      <div class="row2"><label class="inline"><input type="checkbox" class="pe" ${p.enabled ? "checked" : ""}> <b>${esc(p.label)}</b></label>
        <span class="note">${p.ready ? "✅ 可用" : "⛔ " + esc(p.reason || "")}</span></div>
      ${p.sdk_hint ? `<div class="warnbox">${esc(p.sdk_hint)}</div>` : ""}
      <div class="row2"><span class="note" style="width:64px">API Key</span><input type="password" class="pk" placeholder="${cred.set ? (cred.source === "env" ? "使用環境變數 " : "已保存 ") + esc(cred.hint) : n === "anthropic" ? "留空則使用環境變數或 ant auth login" : "sk-…"}" style="flex:1;min-width:200px"><button class="btn pks">保存金鑰</button>${cred.source === "stored" ? `<button class="btn danger pkd">清除</button>` : ""}</div>
      <div class="row2"><span class="note" style="width:64px">模型</span>${models ? `<select class="pm" style="flex:1">${models}${p.models.includes(p.model) || !p.model ? "" : `<option selected>${esc(p.model)}</option>`}</select>` : `<input type="text" class="pm" value="${esc(p.model || "")}" placeholder="${n === "openai" ? "測試連線後從列表選擇" : ""}" style="flex:1">`}</div>
      <div class="row2 note">熔斷器：${esc(p.breaker.state)}${p.breaker.reason ? " · " + esc(p.breaker.reason) : ""} · 今日 ${p.breaker.today}/${p.breaker.per_day} 次 ${p.breaker.state !== "closed" ? `<button class="btn pr">重置熔斷</button>` : ""}</div>
    </div>`;
  }).join("");
  const web = await api("/api/web").catch(() => null);
  openModal("雲端協作與安全", `<div class="settings">
    <div class="note">本地 Qwen4 是常駐核心；Claude / GPT / Codex 只作為「顧問」，由 Qwen 在沒把握時通過 <code>ask_cloud</code> 請教。每次發送前都會經過：網路預檢 → 地區策略 → 隱私遮罩 → 你的確認 → 熔斷 / 限流，全部記錄在稽核日誌。任何一環不通過，就自動退回純本地。</div>
    <h4>地區（依服務商條款，以你實際所在地為準）</h4>
    <div class="row2"><span class="note">實際所在國家 / 地區代碼</span><input type="text" id="csRegion" value="${esc(sec.declared_region || "")}" placeholder="例如 TW、JP、US" style="width:110px;text-transform:uppercase" maxlength="2">
      <label class="inline"><input type="checkbox" id="csEgress" ${sec.check_egress_region !== false ? "checked" : ""}> 同時檢查網路出口地區</label></div>
    <div class="warnbox">地區策略只會「停用」雲端，不會幫你繞過限制：沒填，或所在地區不在服務商支援範圍內（預設清單：CN、HK、MO、RU、BY、IR、KP、SY、CU，請以官方頁面為準），雲端一律停用，系統以純本地模式運行。網路出口地區只是額外的保險，不能替代實際所在地。</div>
    <h4>服務商</h4>${pcards}
    <h4>網路搜尋（web_search）</h4>
    <div class="note">目前可用：${web && web.engines.length ? web.engines.map((e) => ({ deepseek: "DeepSeek", baidu: "百度", brave: "Brave", codex: "Codex" }[e])).join(" → ") : "無"}。DeepSeek、百度和 Brave 是官方 API，需要自己申請金鑰；Codex 用 ChatGPT 訂閱，不需要金鑰但每次約 20–30 秒。讀網頁（web_fetch）不需要金鑰。</div>
    ${["deepseek", "baidu", "brave"].map((k) => { const cr = (web && web.keys[k]) || {}; return `<div class="row2 wk" data-k="${k}"><span class="note" style="width:64px">${{ deepseek: "DeepSeek", baidu: "百度", brave: "Brave" }[k]}</span><input type="password" class="wkv" placeholder="${cr.set ? (cr.source === "env" ? "使用環境變數 " : "已保存 ") + esc(cr.hint) : { deepseek: "DeepSeek API Key（sk-…）", baidu: "千帆平台的 API Key（bce-v3/…）", brave: "Brave Search API Key" }[k]}" style="flex:1;min-width:200px"><button class="btn wks">保存</button>${cr.source === "stored" ? `<button class="btn danger wkd">清除</button>` : ""}</div>`; }).join("")}
    <h4>調用規則</h4>
    <div class="row2"><label class="inline"><input type="checkbox" id="csConfirm" ${c.confirm_each_call !== false ? "checked" : ""}> 每次調用前讓我確認（會顯示遮罩後實際要發送的內容）</label></div>
    <div class="row2"><span class="note">每分鐘最多</span><input type="text" id="csPm" value="${c.limits.per_minute}" style="width:60px"><span class="note">次，每天最多</span><input type="text" id="csPd" value="${c.limits.per_day}" style="width:70px"><span class="note">次</span></div>
    <div class="row2"><span class="note">私密路徑（一行一個；出現在要發送的內容裏會被替換）</span></div>
    <textarea id="csPriv" rows="3" style="width:100%">${esc((sec.private_paths || []).join("\n"))}</textarea>
    <div class="actions"><button class="btn" id="csAudit">稽核日誌</button><button class="btn" id="csTest">保存並重新預檢</button></div>
  </div>`);
  const collect = () => ({
    declared_region: $("#csRegion").value, check_egress_region: $("#csEgress").checked, egress_must_match: true,
    confirm_each_call: $("#csConfirm").checked,
    limits: { per_minute: +$("#csPm").value || 6, per_day: +$("#csPd").value || 100 },
    private_paths: $("#csPriv").value.split("\n"),
    providers: Object.fromEntries([...document.querySelectorAll(".pcard")].map((el) => [el.dataset.p, { enabled: el.querySelector(".pe").checked, model: el.querySelector(".pm").value.trim() }])),
  });
  document.querySelectorAll(".wk").forEach((el) => {
    const k = el.dataset.k;
    el.querySelector(".wks").onclick = async () => { const v = el.querySelector(".wkv").value.trim(); if (!v) return toast("先輸入金鑰"); await api("/api/web/key", { method: "POST", body: { provider: k, key: v } }); toast("金鑰已用 Windows DPAPI 加密保存"); loadDeepSeek(); setTimeout(openCloudSettings, 300); };
    const d = el.querySelector(".wkd"); if (d) d.onclick = async () => { await api("/api/web/key", { method: "POST", body: { provider: k, key: "" } }); setTimeout(openCloudSettings, 300); };
  });
  $("#csTest").onclick = async () => {
    $("#csTest").textContent = "預檢中…";
    await api("/api/cloud/settings", { method: "POST", body: collect() });
    await api("/api/cloud/preflight", { method: "POST" });
    openCloudSettings();
  };
  $("#csAudit").onclick = async () => {
    const rows = await api("/api/cloud/audit");
    openModal("雲端調用稽核日誌", rows.length ? `<div class="audit">${rows.map((r) => `<div style="padding:6px 0;border-bottom:1px solid var(--border)">${esc(r.at)} · ${esc(r.provider)} · ${esc(r.model || "")} · ${r.chars} 字 · <b>${esc(r.result)}</b>${r.redactions && Object.keys(r.redactions).length ? " · 遮罩 " + esc(JSON.stringify(r.redactions)) : ""}${r.ms ? " · " + r.ms + "ms" : ""}</div>`).join("")}</div>` : `<div class="ctx-note">還沒有雲端調用記錄。</div>`);
  };
  document.querySelectorAll(".pcard").forEach((el) => {
    const n = el.dataset.p;
    const pks = el.querySelector(".pks"); if (pks) pks.onclick = async () => { const k = el.querySelector(".pk").value.trim(); if (!k) return toast("先輸入金鑰"); await api("/api/cloud/key", { method: "POST", body: { provider: n, key: k } }); el.querySelector(".pk").value = ""; toast("金鑰已用 Windows DPAPI 加密保存"); setTimeout(openCloudSettings, 600); };
    const del = el.querySelector(".pkd"); if (del) del.onclick = async () => { await api("/api/cloud/key", { method: "POST", body: { provider: n, key: "" } }); openCloudSettings(); };
    const rs = el.querySelector(".pr"); if (rs) rs.onclick = async () => { await api("/api/cloud/reset", { method: "POST", body: { provider: n } }); openCloudSettings(); };
  });
}
function planApprovalCard(ev) {
  const card = h("div", "approval k-plan");
  card.innerHTML = `<div class="ah">📋 Qwen 提交了計劃，等你批准</div><div class="as">批准後它會按計劃動手；不批准可以寫意見讓它改</div>
    <div class="plan-body md"></div>
    <textarea class="fb" placeholder="意見或補充要求（可不填）"></textarea>
    <div class="acts"><button class="btn" data-a="revise">不批准，繼續規劃</button><button class="btn" data-a="ask">批准 · 手動確認</button><button class="btn primary" data-a="auto">批准 · 全自動執行</button></div>`;
  card.querySelector(".plan-body").innerHTML = md(ev.text);
  card.querySelector(".acts").onclick = async (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const a = b.dataset.a, feedback = card.querySelector(".fb").value.trim();
    if (a === "revise" && !feedback && !confirm("沒有寫意見，確定要讓它繼續規劃？")) return;
    await api(`/api/approvals/${ev.id}`, { method: "POST", body: { allow: a !== "revise", mode: a === "revise" ? null : a, feedback } }).catch(() => {});
  };
  card._done = (allow, mode) => {
    card.classList.add("done");
    const fb = card.querySelector(".fb"); if (fb) fb.remove();
    card.querySelector(".acts").innerHTML = `<span class="note">${allow ? (mode === "auto" ? "已批准 · 全自動執行" : "已批准 · 手動確認") : "未批准，繼續規劃"}</span>`;
  };
  return card;
}
function approvalCard(ev) {
  if (ev.kind === "plan") return planApprovalCard(ev);
  const card = h("div", "approval");
  const f = ev.findings && Object.keys(ev.findings).length ? "已遮罩：" + Object.entries(ev.findings).map(([k, v]) => `${k}×${v}`).join("、") : "未發現需要遮罩的內容";
  const kind = ev.kind || "cloud";
  const why = ev.findings && ev.findings["原因"] ? ev.findings["原因"] : "";
  const head = {
    cloud: [`☁ Qwen 想請教 ${esc(ev.provider)}（${esc(ev.model)}）`, `將發送 ${ev.chars} 字 · ${esc(f)}`],
    exec: [`⌘ Qwen 想在本機執行命令`, `${esc(ev.model)}${why ? " · " + esc(why) : ""}`],
    web: [`🌐 ${esc(ev.provider)}`, esc(ev.model)],
    plugin: [`🧩 Qwen 想調用${esc(ev.provider)}`, `來自 plugins/${esc(ev.model)}`],
    computer: [`🖱 Qwen 想${esc(ev.provider)}`, `程式 ${esc(ev.model)} · 允許後可以截圖、點擊、打字（只限這個視窗）`],
  }[kind] || [esc(ev.provider), esc(ev.model)];
  card.classList.add("k-" + kind);
  card.innerHTML = `<div class="ah">${head[0]}</div><div class="as">${head[1]}</div><pre></pre>
    <div class="acts"><button class="btn danger" data-a="deny">拒絕</button><button class="btn" data-a="always">本會話都允許</button><button class="btn primary" data-a="allow">允許這一次</button></div>`;
  card.querySelector("pre").textContent = ev.text;
  card.querySelector(".acts").onclick = async (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const allow = b.dataset.a !== "deny";
    await api(`/api/approvals/${ev.id}`, { method: "POST", body: { allow, remember: b.dataset.a === "always" } }).catch(() => {});
  };
  card._done = (allow) => { card.classList.add("done"); card.querySelector(".acts").innerHTML = `<span class="note">${allow ? "已允許" : "已拒絕"}</span>`; };
  return card;
}
function renderLocalOnly() {
  const on = !!(S.cur && S.cur.state && S.cur.state.local_only);
  $("#btnLocalOnly").classList.toggle("on", on);
  $("#btnLocalOnly").querySelector("span").textContent = on ? "僅本地 · 開" : "僅本地";
  renderMode();
}
/* ================= 權限模式：手動 / 全自動 / 規劃 ================= */
const MODES = ["ask", "auto", "plan"];
const MODE_TOAST = {
  ask: "手動模式：執行命令、上網、雲端調用前會先問你",
  auto: "全自動模式：不再詢問，直接執行（格式化、關機這類不可挽回的操作仍會攔截）",
  plan: "規劃模式：先探索、提出計劃，你批准後再動手",
};
S.draftMode = "ask";
function curMode() { return S.cur ? ((S.cur.state && S.cur.state.perm_mode) || "ask") : S.draftMode; }
function renderMode() {
  const m = curMode();
  $("#selMode").value = m;
  const w = $("#modeWrap");
  MODES.forEach((x) => w.classList.toggle("m-" + x, x === m));
}
async function setMode(mode, quiet) {
  if (!MODES.includes(mode)) return;
  if (S.cur) {
    try { await api(`/api/sessions/${S.cur.id}/mode`, { method: "POST", body: { mode } }); }
    catch (e) { toast(e.message, 4000); renderMode(); return; }
    S.cur.state = { ...(S.cur.state || {}), perm_mode: mode };
  } else S.draftMode = mode;
  renderMode();
  if (!quiet) toast(MODE_TOAST[mode], 3500);
}

/* ================= 引用 / 桌面程式體驗 ================= */
S.quotes = [];
function renderQuotes() {
  const row = $("#quoteRow"); row.innerHTML = "";
  row.classList.toggle("hidden", !S.quotes.length);
  S.quotes.forEach((q, i) => {
    const el = h("div", "quote", `<span class="qt"></span><button title="移除">✕</button>`);
    el.querySelector(".qt").textContent = q;
    el.querySelector("button").onclick = () => { S.quotes.splice(i, 1); renderQuotes(); updateSendState(); };
    row.appendChild(el);
  });
  updateSendState();
}
function quoteText(text) { return text.split("\n").map((l) => "> " + l).join("\n"); }
function hideSelPop() { $("#selPop").classList.add("hidden"); }
function showSelPop(x, y, text) {
  const p = $("#selPop");
  p._text = text;
  p.classList.remove("hidden");
  const w = p.offsetWidth, hgt = p.offsetHeight;
  p.style.left = Math.max(8, Math.min(innerWidth - w - 8, x - w / 2)) + "px";
  p.style.top = Math.max(8, y - hgt - 10) + "px";
}
function selectionInTranscript() {
  const sel = getSelection();
  if (!sel || sel.isCollapsed) return null;
  const text = sel.toString().trim();
  if (!text) return null;
  const node = sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement);
  if (!node || !node.closest("#transcript, .modal-body")) return null;
  return { text, rect: sel.getRangeAt(0).getBoundingClientRect() };
}
function bindDesktopFeel() {
  // 長按拖動圖片、連結、圖示會被瀏覽器拖成檔案：全部禁止（輸入框除外）
  document.addEventListener("dragstart", (e) => { if (!e.target.closest || !e.target.closest("textarea, input")) e.preventDefault(); });
  // 瀏覽器右鍵選單（重新整理、檢視原始碼…）換成自己的：選中文字時顯示「引用 / 複製」
  document.addEventListener("contextmenu", (e) => {
    if (e.target.closest("textarea, input")) return; // 輸入框保留系統的剪下 / 貼上
    e.preventDefault();
    const s = selectionInTranscript();
    if (s) showSelPop(e.clientX, e.clientY, s.text);
  });
  document.addEventListener("mouseup", (e) => {
    if (e.target.closest("#selPop")) return;
    setTimeout(() => {
      const s = selectionInTranscript();
      if (s) showSelPop(s.rect.left + s.rect.width / 2, s.rect.top, s.text);
      else hideSelPop();
    }, 0);
  });
  document.addEventListener("mousedown", (e) => { if (!e.target.closest("#selPop")) hideSelPop(); });
  $("#scroller").addEventListener("scroll", hideSelPop);
  $("#selPop").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const text = $("#selPop")._text || "";
    if (b.dataset.act === "copy") { navigator.clipboard.writeText(text); toast("已複製"); }
    if (b.dataset.act === "quote") { S.quotes.push(text.slice(0, 4000)); renderQuotes(); $("#input").focus(); }
    getSelection().removeAllRanges();
    hideSelPop();
  };
  // 桌面程式裏不需要瀏覽器的縮放 / 拖放開啟檔案
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => { if (!e.target.closest("#composer")) e.preventDefault(); });
}

/* ================= 綁定 ================= */
function bind() {
  bindDesktopFeel();
  $("#scroller").addEventListener("scroll", () => { const sc = $("#scroller"); S.stick = sc.scrollHeight - sc.scrollTop - sc.clientHeight < 80; });
  $("#btnNew").onclick = newSession;
  $("#btnSend").onclick = send;
  $("#btnStop").onclick = () => S.cur && api(`/api/sessions/${S.cur.id}/stop`, { method: "POST" });
  $("#input").addEventListener("input", autosize);
  // Enter 發送（運行中 = 排隊補充）；Ctrl+Enter 在運行中 = 立即傳送
  $("#selMode").onchange = (e) => setMode(e.target.value);
  $("#input").addEventListener("keydown", (e) => {
    // Shift+Tab 輪流切換權限模式（和 Claude Code 一樣）
    if (e.key === "Tab" && e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey) { e.preventDefault(); setMode(MODES[(MODES.indexOf(curMode()) + 1) % MODES.length]); }
  });
  $("#input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send({ now: e.ctrlKey || e.metaKey }); } });
  $("#input").addEventListener("paste", (e) => { const fs = [...(e.clipboardData?.files || [])]; if (fs.length) { e.preventDefault(); addFiles(fs); } });
  const comp = $("#composer");
  comp.addEventListener("dragover", (e) => { e.preventDefault(); comp.classList.add("drag"); });
  comp.addEventListener("dragleave", () => comp.classList.remove("drag"));
  comp.addEventListener("drop", (e) => { e.preventDefault(); comp.classList.remove("drag"); addFiles([...e.dataTransfer.files]); });
  $("#btnAttach").onclick = () => $("#fileInput").click();
  $("#fileInput").onchange = (e) => { addFiles([...e.target.files]); e.target.value = ""; };
  $("#btnCollapse").onclick = () => { $("#app").classList.add("no-side"); $("#btnExpand").classList.remove("hidden"); };
  $("#btnExpand").onclick = () => { $("#app").classList.remove("no-side"); $("#btnExpand").classList.add("hidden"); };
  $("#btnPanel").onclick = () => { const a = $("#app"); if (innerWidth <= 1180) a.classList.toggle("show-panel"); else a.classList.toggle("no-panel"); $("#btnPanel").classList.toggle("active"); };
  $("#btnSearch").onclick = () => { $("#sideSearch").classList.toggle("hidden"); $("#sessionFilter").focus(); };
  $("#sessionFilter").oninput = (e) => { S.filter = e.target.value.trim().toLowerCase(); renderSessions(); };
  $("#btnMemory").onclick = () => { $("#app").classList.remove("no-panel"); if (innerWidth <= 1180) $("#app").classList.add("show-panel"); $("#memSearch").focus(); };
  $("#btnAddMem").onclick = addMemoryDialog;
  $("#btnCloud").onclick = openCloudSettings;
  loadDeepSeek();
  $("#selLang").value = I18N.lang;
  $("#selLang").onchange = (e) => I18N.set(e.target.value);
  $("#envWs").onclick = () => api("/api/workspace/reveal", { method: "POST" });
  $("#envSetup").onclick = () => openSetup(false);
  $("#btnLocalOnly").onclick = async () => {
    if (!S.cur) return toast("先發送第一條消息建立會話");
    const on = !(S.cur.state && S.cur.state.local_only);
    await api(`/api/sessions/${S.cur.id}/local_only`, { method: "POST", body: { on } });
    S.cur.state = { ...(S.cur.state || {}), local_only: on };
    renderLocalOnly();
    toast(on ? "這個會話不會調用任何雲端模型" : "已允許這個會話在需要時請教雲端（仍需預檢通過）");
  };
  $("#btnPick").onclick = async (e) => {
    e.stopPropagation();
    const pop = $("#folderPop");
    if (!pop.classList.contains("hidden")) return closeFolderPop();
    await loadFolders();
    renderFolderPicker(pop,
      (f) => { closeFolderPop(); S.draftFolder = f; renderFolderUI(); },
      async () => { closeFolderPop(); const f = await pickFolder(); if (f) { S.draftFolder = f; renderFolderUI(); } },
      closeFolderPop);
    pop.classList.remove("hidden");
    $("#btnPick").classList.add("open");
    // 視窗矮時縮短列表，不讓選單蓋到輸入框下面
    const listEl = pop.querySelector(".fp-list");
    const limit = $(".composer-wrap").getBoundingClientRect().top - 8;
    const over = pop.getBoundingClientRect().bottom - limit;
    if (over > 0) listEl.style.maxHeight = Math.max(90, listEl.getBoundingClientRect().height - over) + "px";
  };
  $("#btnInstr").onclick = editInstructions;
  $("#envInstr").onclick = editInstructions;
  $("#envFolder").onclick = () => { const f = curFolder(); if (f) api("/api/folders/reveal", { method: "POST", body: { path: f.path } }); };
  $("#envMem").onclick = () => $("#btnMemory").click();
  $("#folderChip").onclick = (e) => {
    e.stopPropagation();
    if (S.cur) { $("#envFolder").click(); return; }
    const m = $("#folderMenu");
    if (!m.classList.contains("hidden")) { m.classList.add("hidden"); return; }
    m.innerHTML = "";
    const list = h("div");
    folderRows(list, (f) => { S.draftFolder = f; m.classList.add("hidden"); renderFolderUI(); });
    m.appendChild(list);
    m.appendChild(h("div", "land-sep"));
    const pick = h("button", "land-row land-pick", `<span>選擇資料夾</span><svg class="chev-d" viewBox="0 0 24 24"><path d="m7 10 5 5 5-5"/></svg>`);
    const close = () => m.classList.add("hidden");
    pick.onclick = (ev) => {
      ev.stopPropagation();
      renderFolderPicker(m,
        (f) => { close(); S.draftFolder = f; renderFolderUI(); },
        async () => { close(); const f = await pickFolder(); if (f) { S.draftFolder = f; renderFolderUI(); } },
        close);
    };
    m.appendChild(pick);
    m.classList.remove("hidden");
  };
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#folderMenu")) $("#folderMenu").classList.add("hidden");
    if (!e.target.closest("#folderPop") && !e.target.closest("#btnPick")) closeFolderPop();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    closeFolderPop();
    $("#folderMenu").classList.add("hidden");
  });
  let memT; $("#memSearch").oninput = () => { clearTimeout(memT); memT = setTimeout(loadMemories, 250); };
  $("#titleBtn").onclick = (e) => { e.stopPropagation(); toggleTitleMenu(); };
  $("#titleMenu").onclick = (e) => { const b = e.target.closest("button"); if (b) titleAction(b.dataset.act); };
  document.addEventListener("click", (e) => { if (!e.target.closest("#titleMenu") && !e.target.closest("#titleBtn") && !e.target.closest(".more")) toggleTitleMenu(false); });
  $("#modalClose").onclick = closeModal;
  $("#modal").onclick = (e) => { if (e.target.id === "modal") closeModal(); };
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });
  $("#btnLog").onclick = showLog;
  $("#btnDebug").onclick = showDebug;
  $("#btnRuntime").onclick = async () => {
    const stop = $("#btnRuntime").dataset.mode === "stop";
    if (stop && !confirm("停止 llama-server？（會卸載模型）")) return;
    try { const r = await api(stop ? "/api/runtime/stop" : "/api/runtime/start", { method: "POST" }); toast(stop ? r.msg : "正在載入模型（33GB，約 1–2 分鐘）…可點右上角日誌查看進度"); } catch (e) { toast(e.message, 5000); }
    setTimeout(pollStatus, 800);
  };
  $("#selEffort").onchange = (e) => api("/api/settings", { method: "POST", body: { generation: { reasoning_effort: e.target.value } } }).then(() => toast("思考強度：" + e.target.selectedOptions[0].text));
  $("#selProfile").onchange = changeProfile;
  $("#selBudget").onchange = (e) => api("/api/settings", { method: "POST", body: { budget: { l1_tokens: +e.target.value } } }).then(() => { toast("L1 預算：" + e.target.selectedOptions[0].text); refreshContext(); });
}

(async function init() {
  bind();
  await pollStatus();
  setInterval(pollStatus, 3000);
  loadCloud();
  setInterval(loadCloud, 15000);
  await loadSessions();
  await loadFolders();
  const last = localStorage.getItem("ha.cur");
  if (last && S.sessions.some((s) => s.id === last)) await openSession(last);
  else await enterDraft();
  autosize();
})();

/* ================= 輸出內容（右欄）：Qwen 建立 / 修改的檔案，點擊預覽 ================= */
const OUTPUT_TOOLS = ["fs_write", "fs_edit"];
S.outputs = [];
S.editing = new Set();
function fileUrl(path) { return `/files/${S.cur.id}/` + String(path).replace(/\\/g, "/").split("/").map(encodeURIComponent).join("/"); }
async function loadOutputs() {
  if (!S.cur) { S.outputs = []; renderOutputs(); return; }
  try { S.outputs = await api(`/api/sessions/${S.cur.id}/outputs`); } catch { S.outputs = []; }
  S.editing.clear();
  renderOutputs();
}
function markEditing(rawArgs) {
  let a = {}; try { a = JSON.parse(rawArgs || "{}"); } catch {}
  if (!a.path) return;
  S.editing.add(a.path);
  renderOutputs();
}
const OUT_ICON = { image: "🖼", video: "🎬", audio: "🔊", html: "🌐", pdf: "📄", text: "</>" };
function renderOutputs() {
  const box = $("#outList"); if (!box) return;
  const base = (p) => String(p).replace(/^.*[\/]/, "").toLowerCase();
  const editing = new Set([...S.editing].map(base));
  const known = new Set(S.outputs.map((o) => base(o.path)));
  const fresh = [...S.editing].filter((p) => !known.has(base(p)));
  box.innerHTML = "";
  $("#outCount").textContent = S.outputs.length ? `${S.outputs.length} 個檔案` : "";
  if (!S.outputs.length && !fresh.length) { box.innerHTML = `<div class="ctx-note">Qwen 在這個會話裏建立或修改的檔案會列在這裏，點擊預覽。</div>`; return; }
  for (const p of fresh) box.appendChild(h("div", "out-item editing", `<span class="oi">✎</span><span class="on">${esc(p.replace(/^.*[\/]/, ""))}</span><span class="os">編輯中…</span>`));
  for (const o of S.outputs) {
    const busy = editing.has(base(o.path));
    const tag = busy ? "編輯中…" : !o.exists ? "已刪除" : o.action === "created" ? "新建" : `修改 ${o.edits || 1} 次`;
    const it = h("button", "out-item" + (o.exists ? "" : " gone") + (busy ? " editing" : ""),
      `<span class="oi">${OUT_ICON[o.kind] || "</>"}</span><span class="on" title="${esc(o.path)}">${esc(o.name)}</span><span class="os">${tag}</span>`);
    if (o.exists) it.onclick = () => previewFile(o);
    box.appendChild(it);
  }
}
async function previewFile(o) {
  const url = fileUrl(o.path);
  const tools = `<div class="pv-tools"><span class="env-dim ellipsis" title="${esc(o.path)}">${esc(o.path)}</span>
    <button class="btn" id="pvReveal">在檔案總管顯示</button>${o.kind === "html" ? `<button class="btn" id="pvSrc">原始碼</button><button class="btn" id="pvReload">重新載入</button>` : ""}<button class="btn" id="pvOpen">在新視窗打開</button></div>`;
  let body = "";
  if (o.kind === "image") body = `<img class="pv-img" src="${url}">`;
  else if (o.kind === "video") body = `<video class="pv-img" src="${url}" controls autoplay loop></video>`;
  else if (o.kind === "audio") body = `<audio src="${url}" controls></audio>`;
  else if (o.kind === "html" || o.kind === "pdf") body = `<iframe class="pv-frame" sandbox="allow-scripts allow-forms allow-modals" src="${url}"></iframe><pre class="pv-code hidden"></pre>`;
  else body = `<pre class="pv-code">載入中…</pre>`;
  openModal(o.name, tools + body);
  $("#modal .modal-card").classList.add("wide");
  $("#pvOpen").onclick = () => window.open(url, "_blank");
  $("#pvReveal").onclick = () => api("/api/folders/reveal", { method: "POST", body: { path: o.path.replace(/[\\/][^\\/]*$/, "") } });
  const loadText = async (pre) => { const r = await fetch(url); const t = await r.text(); pre.textContent = t.length > 400000 ? t.slice(0, 400000) + "\n……（檔案太大，只顯示開頭）" : t; };
  if (o.kind === "text") loadText($("#modal .pv-code"));
  if (o.kind === "html") {
    $("#pvSrc").onclick = () => { const f = $("#modal .pv-frame"), pre = $("#modal .pv-code"); const showSrc = pre.classList.contains("hidden"); f.classList.toggle("hidden", showSrc); pre.classList.toggle("hidden", !showSrc); $("#pvSrc").textContent = showSrc ? "預覽" : "原始碼"; if (showSrc) loadText(pre); };
    $("#pvReload").onclick = () => { const f = $("#modal .pv-frame"); f.src = url + "?t=" + Date.now(); };
  }
}
