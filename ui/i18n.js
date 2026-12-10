"use strict";
/* Horizon Agents 介面語言：繁體中文（原文）/ 简体中文 / English。
   原理：介面文字都以繁體寫在程式裏；這裏用 MutationObserver 把新出現的介面文字即時翻譯。
   - 简体：先換大陸用語（資料夾→文件夹、設定→设置…），再逐字轉換；
   - English：整句對照 → 動態句式規則 → 常用詞替換。
   模型回答、你的消息、程式碼、檔名等「內容」區域不翻譯。 */
window.I18N = (() => {
  const LANGS = { "zh-Hant": "繁體中文", "zh-Hans": "简体中文", en: "English" };
  // 預設語言：介面裏選過的 → 安裝程式寫入的（config.json → ui.lang）→ 瀏覽器 / 系統語言
  const systemLang = () => {
    for (const l of navigator.languages || [navigator.language || ""]) {
      const x = String(l).toLowerCase();
      if (x.startsWith("zh")) return /hant|-tw|-hk|-mo/.test(x) ? "zh-Hant" : "zh-Hans";
      if (x) return "en";
    }
    return "zh-Hant";
  };
  let saved = null;
  try { saved = localStorage.getItem("ha.lang"); } catch { /* 無痕模式等 */ }
  let lang = saved || window.HA_DEFAULT_LANG || systemLang();
  if (!LANGS[lang]) lang = "zh-Hant";

  /* ---------------- 繁 → 简 ---------------- */
  const T2S_PHRASES = [
    ["檔案總管", "文件资源管理器"], ["資料夾", "文件夹"], ["檔案", "文件"], ["設定", "设置"], ["預設", "默认"],
    ["介面", "界面"], ["程式碼", "代码"], ["程式", "程序"], ["網路", "网络"], ["記憶體", "内存"], ["硬碟", "硬盘"],
    ["伺服器", "服务器"], ["訊息", "消息"], ["螢幕", "屏幕"], ["影片", "视频"], ["使用者", "用户"], ["支援", "支持"],
    ["選單", "菜单"], ["搜尋", "搜索"], ["載入", "加载"], ["視窗", "窗口"], ["剪下", "剪切"], ["貼上", "粘贴"],
    ["金鑰", "密钥"], ["儲存", "保存"], ["資訊", "信息"], ["專案", "项目"], ["快取", "缓存"], ["工作列", "任务栏"],
    ["系統匣", "系统托盘"], ["圖示", "图标"], ["指令", "命令"], ["登入", "登录"], ["連線", "连接"], ["重新整理", "刷新"],
    ["檢視原始碼", "查看源代码"], ["數位簽章", "数字签名"], ["品質", "质量"], ["離線", "离线"], ["軟體", "软件"],
    ["硬體", "硬件"], ["驅動程式", "驱动程序"], ["範本", "模板"], ["變數", "变量"], ["函式", "函数"], ["參數", "参数"],
    ["頻寬", "带宽"], ["解析度", "分辨率"], ["稽核", "审计"], ["滑鼠", "鼠标"], ["物件", "对象"], ["列印", "打印"],
    ["預檢", "预检"], ["遮罩", "脱敏"], ["開啟", "打开"], ["點擊", "点击"], ["線程", "线程"],
    ["顯示卡", "显卡"], ["顯存", "显存"], ["內顯", "核显"], ["獨顯", "独显"], ["偵測", "检测"], ["建立", "创建"],
    ["解除安裝", "卸载"], ["捷徑", "快捷方式"], ["元件", "组件"], ["虛擬環境", "虚拟环境"],
  ];
  const T2S_CHARS =
    "並并個个來来側侧備备僅仅內内刪删則则動动務务區区協协參参單单啟启員员問问國国圍围圖图執执報报塊块壓压夾夹" +
    "實实寫写將将專专尋寻對对層层幫帮庫库強强彈弹後后徑径從从態态憶忆戶户擇择擊击擾扰換换敗败數数斷断時时暫暂" +
    "會会條条極极標标機机檔档檢检欄栏權权歷历歸归決决沒没測测準准溫温瀏浏為为無无狀状現现環环產产當当發发確确" +
    "碼码稱称筆笔範范簽签籤签約约純纯級级組组結结絕绝給给統统綁绑經经網网緒绪線线編编縮缩總总繞绕脫脱與与舊旧" +
    "萬万號号裏里裡里裝装製制複复規规視视覺觉覽览訂订計计訊讯記记設设許许訴诉試试話话誌志認认調调請请護护讀读" +
    "變变讓让貼贴資资賴赖躍跃載载輪轮輯辑輸输這这連连進进運运過过選选還还釋释錄录鍵键鎖锁鐘钟鑰钥長长閉闭開开" +
    "間间閱阅關关階阶際际隨随險险隱隐離离雲云響响頁页項项預预頭头題题額额顧顾顯显駐驻驅驱驗验驟骤體体點点" +
    "達达誤误錯错證证帳账傳传遞递嗎吗麼么聽听說说樣样種种歡欢夠够匯汇屬属節节獲获儲储據据擬拟臨临臺台灣湾廣广" +
    "東东門门們们兩两嚴严亂乱書书買买賣卖團团園园寬宽導导屆届華华賽赛錢钱鐵铁銀银鏡镜頻频風风飛飞餘余馬马魚鱼" +
    "鳥鸟麥麦黃黄齊齐齒齿龍龙龜龟畫画異异療疗盡尽監监盤盘眾众礎础禮礼稅税穩稳窮穷競竞簡简糧粮紀纪紅红納纳紙纸" +
    "細细終终絲丝綠绿維维綜综緊紧練练縣县績绩續续罰罚職职聯联聲声腦脑臉脸舉举興兴藝艺藥药蘭兰處处蟲虫術术衛卫" +
    "衝冲補补見见親亲觀观討讨訓训託托訪访評评詞词詩诗該该詳详語语課课談谈論论謝谢識识議议譯译豐丰負负財财責责" +
    "貨货質质費费賓宾賞赏贊赞軌轨軍军軟软較较輕轻輛辆辦办農农邊边遠远適适遲迟遺遗郵邮鄉乡醫医針针鈕钮銷销鋪铺" +
    "鏈链閃闪閒闲閣阁隊队陰阴陳陈陸陆隻只雙双雜杂雞鸡難难電电靈灵靜静韓韩頂顶順顺須须領领顏颜願愿類类飯饭飲饮" +
    "館馆髮发鬥斗鬧闹麗丽黨党齡龄億亿優优價价傷伤儀仪兒儿冊册凍冻劃划劇剧勝胜勞劳勵励匯汇卻却厭厌歲岁殺杀氣气" +
    "減减湯汤滅灭滿满漢汉濕湿災灾煙烟燈灯爭争爺爷犧牺獨独獻献瑪玛瓊琼產产畢毕盜盗瞭了矯矫碩硕礦矿禍祸窩窝" +
    "競竞筍笋築筑籃篮紋纹紐纽紛纷紹绍統统緝缉縱纵繼继纖纤罷罢羅罗習习聞闻聖圣肅肃膽胆膚肤艱艰蓋盖蔣蒋薦荐虛虚" +
    "號号蠶蚕襪袜覆覆觸触詢询誠诚誦诵諾诺謀谋謂谓謹谨譜谱貝贝貢贡貫贯販贩貧贫貪贪貴贵貸贷貿贸賀贺賃赁賄贿資资" +
    "賈贾賊贼賬账賭赌賴赖贈赠贏赢趨趋跡迹踐践蹤踪車车軒轩軸轴較较輔辅輝辉輩辈辯辩遜逊遞递鄭郑醜丑釣钓鈴铃鉛铅" +
    "銅铜銳锐鋼钢錦锦鍋锅鍛锻鎮镇鏽锈鑒鉴問问閘闸闖闯陣阵陽阳隸隶雖虽雛雏霧雾靂雳韋韦韻韵頌颂預预頑顽頒颁頓顿" +
    "頗颇頸颈頻频顆颗顛颠颱台飄飘飽饱餅饼養养駕驾駛驶騎骑騰腾驚惊驢驴髒脏鬆松魯鲁鮮鲜鯨鲸鴨鸭鵝鹅鶴鹤鹽盐麵面" +
    "黴霉鼴鼹齋斋齣出鈍钝鉤钩銜衔鋁铝錫锡鍍镀鎂镁鐲镯閥阀闊阔闡阐隕陨韌韧頰颊颯飒餵喂馳驰駁驳騙骗驟骤鬱郁" +
    "淚泪漁渔潛潜澀涩濃浓瀑瀑灑洒爐炉牽牵猶犹獎奖瑣琐癒愈盞盏瞞瞒矚瞩硃朱禦御稈秆窺窥竊窃筧笕箋笺簍篓糾纠紡纺" +
    "絞绞綱纲緩缓緻致縫缝繃绷纏缠罈坛羨羡聳耸膩腻艙舱莊庄蒼苍蓮莲蕭萧薑姜藍蓝虧亏蝕蚀襲袭覽览訛讹訝讶詐诈" +
    "誇夸誕诞誘诱諧谐諷讽謊谎謠谣譴谴豎竖豬猪賠赔賦赋賤贱趕赶蹟迹軀躯轉转轟轰辭辞迴回適适鄰邻釀酿鈔钞鈣钙" +
    "鉅钜銘铭鋒锋錘锤鍊炼鎊镑鏟铲鐘钟闆板闢辟陝陕險险隴陇雋隽靄霭鞏巩頃顷頤颐顫颤颳刮颶飓飼饲餓饿餡馅饒饶" +
    "驕骄驛驿髏髅鬍胡鯉鲤鳳凤鴻鸿鷹鹰麼么黏黏鼓鼓齲龋龐庞龕龛";
  const S = new Map();
  // 先用 Windows 生成的完整字表（t2s-data.js）打底，再用上面的手寫表覆蓋（系統表沒收「後→后」這類字）
  const FULL = window.T2S_FULL || "";
  for (let i = 0; i + 1 < FULL.length; i += 2) S.set(FULL[i], FULL[i + 1]);
  for (let i = 0; i + 1 < T2S_CHARS.length; i += 2) S.set(T2S_CHARS[i], T2S_CHARS[i + 1]);
  function toHans(s) {
    for (const [a, b] of T2S_PHRASES) if (s.includes(a)) s = s.split(a).join(b);
    let out = "";
    for (const ch of s) out += S.get(ch) || ch;
    return out;
  }

  /* ---------------- English ---------------- */
  const EN = {
    "新對話": "New chat", "搜尋": "Search", "記憶庫": "Memory", "收起側欄": "Collapse sidebar", "展開側欄": "Expand sidebar",
    "搜尋會話…": "Search chats…", "啟動": "Start", "停止": "Stop", "檢查中…": "Checking…", "更多": "More",
    "重新命名": "Rename", "在同一資料夾開新對話": "New chat in this folder", "在檔案總管開啟資料夾": "Open folder in Explorer",
    "手動壓縮最舊一輪": "Compact the oldest turn", "刪除會話": "Delete chat",
    "調試：查看發給模型的實際內容": "Debug: what the model actually receives", "llama-server 日誌": "llama-server log", "右側面板": "Side panel",
    "選擇資料夾…": "Choose folder…", "新增指示": "Add instructions", "建立 HORIZON.md": "Create HORIZON.md", "編輯指示": "Edit instructions",
    "這個會話還沒有消息": "No messages in this chat yet", "從列表移除": "Remove from list",
    "給 Horizon 發送消息（Enter 發送，Shift+Enter 換行，可貼上 / 拖入圖片）": "Message Horizon (Enter to send, Shift+Enter for a new line, paste or drop images)",
    "附加圖片": "Attach images", "發送": "Send",
    "給 Horizon 發送消息（Enter 發送，Shift+Enter 換行，可貼上 / 拖入圖片和文件）": "Message Horizon (Enter to send, Shift+Enter for a new line, paste or drop images and files)",
    "補充說明…（Enter 排隊，模型下一步會看到；Ctrl+Enter 立即傳送）": "Add to the running task… (Enter queues it for the next step; Ctrl+Enter sends now)",
    "補充（排隊，模型下一步會看到；Ctrl+Enter 立即傳送）": "Add to task (queued for the next step; Ctrl+Enter sends now)",
    "附加圖片或文件": "Attach images or files", "立即傳送": "Send now", "排隊中 · 模型下一步會看到": "Queued · the model sees it at its next step",
    "立即插入中…": "Interrupting to insert…", "任務進行中的補充": "Added while running", "優先補充 · 已立即插入": "Priority · sent immediately",
    "取回輸入框修改": "Edit", "取消這條補充": "Cancel",
    "中止模型正在生成的這一步，馬上帶上這條補充重新開始": "Interrupt the current step and restart it with this message", "思考": "Thinking", "L1 預算": "L1 budget", "上下文": "Context", "上下文越短，越多專家權重能留在顯存，生成越快；切換會重啟模型": "Shorter context leaves room for more expert weights in VRAM, so generation is faster; switching restarts the model", "模型正在處理任務，等這一輪結束再切換": "The model is busy; switch after this turn finishes", "不支援的方案": "Unsupported setting","僅本地": "Local only", "僅本地 · 開": "Local only · on",
    "開啟後，這個會話絕不調用雲端模型": "When on, this chat never calls cloud models",
    "極高": "Max", "高": "High", "低": "Low", "關": "Off", "開": "On",
    "環境": "Environment", "指示": "Instructions", "新增": "Add", "工作區": "Workspace", "記憶": "Memory", "模型": "Model",
    "運行中": "Running", "上下文窗口": "Context window", "MTP 推測解碼": "MTP speculative decoding", "視覺（mmproj）": "Vision (mmproj)",
    "向量索引": "Vector index", "全文檢索": "Full-text search", "速度": "Speed", "雲端協作": "Cloud collaboration", "設定": "Settings",
    "運行模式": "Mode", "純本地": "Local only", "混合運行": "Hybrid", "預檢中…": "Preflight…", "未啟用": "Disabled", "可用": "Available",
    "硬體溫度": "Hardware temperature", "守護中": "Guarding", "降溫暫停中": "Paused to cool down", "已關閉": "Off",
    "需 PawnIO 驅動": "Needs PawnIO driver", "需管理員權限": "Needs admin rights", "讀不到": "Unavailable", "記憶體": "RAM",
    "背景資訊": "Context", "記憶層級": "Memory tiers", "＋ 新增": "＋ Add", "搜尋 L2 / L3…": "Search L2 / L3…", "磁碟": "Disk",
    "介面語言": "Language",
    "L1 · 活躍工作記憶": "L1 · Active working memory", "GPU / KV Cache · 當前任務與近期對話": "GPU / KV cache · current task and recent turns",
    "L2 · 專案記憶": "L2 · Project memory", "階段摘要 · 歸檔原文 · 工具輸出": "Stage summaries · archived turns · tool output",
    "L3 · 長期記憶": "L3 · Long-term memory", "跨專案經驗 · 決策 · 實驗結果": "Cross-project lessons · decisions · results",
    "L4 · 原始資料": "L4 · Raw data",
    "系統規則": "System rules", "工具定義": "Tool definitions", "鎖定記憶 / 計劃": "Pinned memory / plan", "階段摘要 (L2)": "Stage summaries (L2)",
    "對話歷史 (L1)": "Chat history (L1)", "自動召回 (L2/L3)": "Auto recall (L2/L3)", "輸出預留": "Output reserve",
    "發送第一條消息後顯示本輪上下文組成。": "Send a first message to see this turn's context breakdown.",
    "發送消息後顯示本輪上下文組成。": "Send a message to see this turn's context breakdown.",
    "載入中…": "Loading…", "載入中": "Loading", "未啟動": "Not started", "Harness 未連接": "Harness disconnected", "按需 · 在 SSD": "On demand · on SSD",
    "思考過程": "Thinking", "思考中…": "Thinking…", "以下輪次已壓縮歸檔到 L2（模型看到的是階段摘要）": "The turns below were compacted into L2 (the model sees their stage summary)",
    "以下輪次在 L1 工作記憶中": "The turns below are in L1 working memory", "連接模型…": "Connecting to the model…", "等待模型…": "Waiting for the model…",
    "回答中…": "Answering…", "雲端思考中…": "The cloud is thinking…", "壓縮記憶…": "Compacting memory…", "等待你確認雲端調用…": "Waiting for your approval…", "等待你確認操作視窗…": "Waiting for your approval…", "操作視窗中…": "Controlling the window…",
    "允許這一次": "Allow once", "本會話都允許": "Allow for this chat", "拒絕": "Deny", "已允許": "Allowed", "已拒絕": "Denied",
    "權限": "Permissions", "手動": "Ask", "全自動": "Auto", "規劃": "Plan",
    "權限模式（Shift+Tab 切換）：手動 = 需要時先問你；全自動 = 不問直接做；規劃 = 先探索、提計劃，你批准後再動手":
      "Permission mode (Shift+Tab to cycle): Ask = asks you when needed; Auto = acts without asking; Plan = explores and proposes a plan, acts after you approve",
    "手動模式：執行命令、上網、雲端調用前會先問你": "Ask mode: asks you before running commands, going online or calling the cloud",
    "全自動模式：不再詢問，直接執行（格式化、關機這類不可挽回的操作仍會攔截）": "Auto mode: acts without asking (irreversible operations like formatting or shutdown are still blocked)",
    "規劃模式：先探索、提出計劃，你批准後再動手": "Plan mode: explores and proposes a plan first, acts after you approve",
    "📋 Qwen 提交了計劃，等你批准": "📋 Qwen submitted a plan for your approval", "批准後它會按計劃動手；不批准可以寫意見讓它改": "Once approved it carries out the plan; otherwise leave feedback so it can revise",
    "意見或補充要求（可不填）": "Feedback or extra requirements (optional)", "不批准，繼續規劃": "Keep planning", "批准 · 手動確認": "Approve · ask mode", "批准 · 全自動執行": "Approve · auto mode",
    "已批准 · 全自動執行": "Approved · auto mode", "已批准 · 手動確認": "Approved · ask mode", "未批准，繼續規劃": "Not approved, still planning",
    "沒有寫意見，確定要讓它繼續規劃？": "No feedback given. Keep planning anyway?", "等待你批准計劃…": "Waiting for you to approve the plan…",
    "參數": "Arguments", "結果": "Result", "執行中…": "Running…", "（沒有結果）": "(no result)", "複製": "Copy", "已複製": "Copied", "引用": "Quote",
    "移除": "Remove", "已停止": "Stopped",
    "雲端協作與安全": "Cloud collaboration & security", "服務商": "Providers", "調用規則": "Call rules",
    "地區（依服務商條款，以你實際所在地為準）": "Region (per the providers' terms, based on where you actually are)",
    "實際所在國家 / 地區代碼": "Country / region code where you are", "同時檢查網路出口地區": "Also check the network egress region",
    "每次調用前讓我確認（會顯示遮罩後實際要發送的內容）": "Ask me before every call (shows the exact masked content to be sent)",
    "每分鐘最多": "Max per minute", "次，每天最多": "calls; max per day", "次": "calls",
    "私密路徑（一行一個；出現在要發送的內容裏會被替換）": "Private paths (one per line; replaced if they appear in outgoing content)",
    "稽核日誌": "Audit log", "保存並重新預檢": "Save & run preflight", "保存金鑰": "Save key", "清除": "Clear", "重置熔斷": "Reset breaker",
    "測試連線後從列表選擇": "Pick from the list after testing the connection", "留空 = 用 Codex 預設模型": "Empty = Codex's default model",
    "留空則使用環境變數或 ant auth login": "Empty = use the environment variable or ant auth login",
    "本地 Qwen4 是常駐核心；Claude / GPT / Codex 只作為「顧問」，由 Qwen 在沒把握時通過": "Local Qwen4 is the core; Claude / GPT / Codex act only as advisors that Qwen consults through",
    "請教。每次發送前都會經過：網路預檢 → 地區策略 → 隱私遮罩 → 你的確認 → 熔斷 / 限流，全部記錄在稽核日誌。任何一環不通過，就自動退回純本地。":
      "when it is unsure. Every call goes through: network preflight → region policy → privacy masking → your approval → circuit breaker / rate limit, all recorded in the audit log. If any step fails, it falls back to local only.",
    "地區策略只會「停用」雲端，不會幫你繞過限制：沒填，或所在地區不在服務商支援範圍內（預設清單：CN、HK、MO、RU、BY、IR、KP、SY、CU，請以官方頁面為準），雲端一律停用，系統以純本地模式運行。網路出口地區只是額外的保險，不能替代實際所在地。":
      "The region policy only ever disables the cloud; it never helps get around restrictions. If no region is set, or your region is not supported by the provider (default list: CN, HK, MO, RU, BY, IR, KP, SY, CU — check the official pages), the cloud stays disabled and the system runs local only. The network egress region is an extra safeguard and does not replace your actual location.",
    "本機 Codex CLI，用你的 ChatGPT 訂閱登入，不需要 API Key，用量算在訂閱額度裏。每次請教都在「只回答」模式運行：不能執行命令、不能讀寫檔案、不能上網，會話不保存。":
      "Local Codex CLI signed in with your ChatGPT subscription — no API key needed; usage counts against your plan. Consultations run in answer-only mode: no commands, no file access, no browsing, and the session is not saved.",
    "新增記憶": "New memory", "標題": "Title", "內容：寫成脫離上下文也能看懂的一段話": "Content: write it so it makes sense on its own",
    "標籤，逗號分隔（可選）": "Tags, comma separated (optional)", "鎖定到 L1": "Pin to L1", "解除鎖定": "Unpin", "刪除": "Delete",
    "L3 長期記憶（跨專案）": "L3 long-term memory (all projects)", "L2 專案記憶（僅本專案）": "L2 project memory (this project only)",
    "還沒有記憶。模型用 memory_write 寫入，或對話被壓縮時自動產生。": "No memories yet. The model writes them with memory_write, or they are created when a chat is compacted.",
    "沒有匹配的記憶": "No matching memories", "保存": "Save", "取消": "Cancel", "建立": "Create",
    "啟動命令": "Launch command", "日誌（每 2 秒刷新）": "Log (refreshes every 2 s)", "（還沒有日誌：點左下角「啟動」）": "(No log yet: click Start at the bottom left)",
    "調試：上下文組裝": "Debug: context assembly", "調試：發給模型的實際內容": "Debug: what the model receives",
    "渲染完整 Prompt（chat template 套用後）": "Render the full prompt (after the chat template)", "渲染中…": "Rendering…",
    "本會話還沒有請求記錄（服務重啟後會清空）。發一條消息再來看。": "No requests recorded for this chat yet (cleared on restart). Send a message first.",
    "已保存，下一條消息起生效": "Saved; takes effect from the next message",
    "已打開資料夾選擇視窗（可能在瀏覽器後面）": "Folder picker opened (it may be behind this window)", "先選一個工作資料夾": "Pick a working folder first",
    "先發送第一條消息建立會話": "Send a first message to create the chat", "這個會話不會調用任何雲端模型": "This chat will not call any cloud model",
    "已允許這個會話在需要時請教雲端（仍需預檢通過）": "This chat may consult the cloud when needed (preflight still applies)",
    "金鑰已用 Windows DPAPI 加密保存": "Key saved, encrypted with Windows DPAPI", "先輸入金鑰": "Enter a key first",
    "模型服務還沒就緒：點左下角「啟動」，等狀態變成「運行中」": "The model isn't ready: click Start at the bottom left and wait for Running",
    "正在載入模型（33GB，約 1–2 分鐘）…可點右上角日誌查看進度": "Loading the model (33 GB, about 1–2 min)… see the log at the top right",
    "停止 llama-server？（會卸載模型）": "Stop llama-server? (This unloads the model.)", "新的會話名稱": "New chat name", "圖片": "Image",
    "未發現需要遮罩的內容": "nothing needed masking", "還沒有雲端調用記錄。": "No cloud calls yet.", "雲端調用稽核日誌": "Cloud call audit log",
    "點擊在檔案總管中開啟": "Click to open in Explorer", "在檔案總管中開啟": "Open in Explorer",
    "Qwen 的工作區：記憶檔案、筆記（點擊在檔案總管開啟）": "Qwen's workspace: memory files and notes (click to open in Explorer)",
    "啟動時在 UAC 視窗允許「Horizon 溫度感測器」以管理員權限運行": "Allow the Horizon temperature sensor in the UAC prompt at startup",
    "CPU / 記憶體溫度需要 PawnIO 驅動（LibreHardwareMonitor 使用的簽名驅動）": "CPU / RAM temperatures need the PawnIO driver (the signed driver LibreHardwareMonitor uses)",
    "本輪有圖片，正在載入視覺模組（約 10–20 秒）…": "This turn has an image; loading the vision module (about 10–20 s)…",
    "✅ 可用": "✅ Available", "（Codex 預設）": "(Codex default)", "例如 TW、JP、US": "e.g. TW, JP, US", "未填": "not set",
    "—— 每次對話都會放進系統提示，告訴模型這個資料夾的背景和規矩。": "— added to the system prompt in every chat, telling the model about this folder's background and rules.",
    "將發送": "Will send", "日誌": "Log", "上下文": "Context", "預檢": "Preflight", "預算": "Budget", "計時": "Timings",
  };
  // 硬體與模型設定頁
  Object.assign(EN, {
    "硬體與模型設定": "Hardware & model setup", "硬體偵測、llama.cpp、模型檔和地區": "Hardware detection, llama.cpp, model file and region",
    "第一次使用：確認下面四項，Horizon 會按你的硬體為 Qwen4-35B-A3B 調好參數，然後啟動模型。": "First run: confirm the four items below. Horizon tunes Qwen4-35B-A3B for your hardware, then starts the model.",
    "1. 硬體": "1. Hardware", "2. 推理引擎（llama.cpp）": "2. Inference engine (llama.cpp)", "3. 模型（Qwen4-35B-A3B GGUF）": "3. Model (Qwen4-35B-A3B GGUF)", "4. 所在地區": "4. Region",
    "重新偵測": "Detect again", "瀏覽…": "Browse…", "下載官方構建": "Download official build", "（還沒有）": "(none yet)", "（沒有在常見位置找到）": "(not found in the usual places)",
    "從 GitHub 的 ggml-org/llama.cpp 下載最新的官方 Release，按 GitHub 提供的 SHA256 校驗後解壓到安裝目錄的 runtime\\llama.cpp。": "Downloads the latest official ggml-org/llama.cpp release from GitHub, checks it against GitHub's SHA256, and unpacks it to runtime\\llama.cpp in the install folder.",
    "這個檔名看起來不是 Qwen4-35B-A3B。Horizon Agents 只針對這個模型適配（思考開關、對話模板、預算參數），其他模型可能無法正常工作。": "This file name doesn't look like Qwen4-35B-A3B. Horizon Agents is tuned for that model only (thinking switch, chat template, budgets); other models may not work.",
    "請選擇…": "Choose…", "其他": "Other", "兩位代碼": "2-letter code", "用於雲端顧問的地區策略；只保存在本機的 config.json。": "Used for the cloud-advisor region policy; stored only in your local config.json.",
    "按硬體重新推算上下文、線程、批次和提示快取（會覆蓋手動調整）": "Recompute context, threads, batch and prompt cache from the hardware (overwrites manual tuning)",
    "保存並啟動模型": "Save and start the model", "請選擇所在地區": "Choose your region", "已保存，模型重新載入中…": "Saved, reloading the model…", "已保存": "Saved",
    "沒有偵測到顯示卡": "No graphics card detected", "還沒有 config.json": "no config.json yet", "找不到 llama-server.exe": "llama-server.exe not found",
    "還沒有選擇模型檔": "no model file chosen", "還沒有選擇所在地區": "no region chosen",
    "純 CPU": "CPU only",
    "需下載感測元件": "Needs sensor files", "下載元件中…": "Downloading…",
    "點擊下載 LibreHardwareMonitor（MPL-2.0，約 7MB，從官方 GitHub 下載並校驗 SHA256）": "Click to download LibreHardwareMonitor (MPL-2.0, ~7MB, from the official GitHub release, SHA256-checked)",
    "CPU / 記憶體溫度需要 PawnIO 驅動（LibreHardwareMonitor 使用的簽名驅動）。點擊打開官方下載頁，安裝後重新打開 Horizon": "CPU / RAM temperatures need the PawnIO driver (the signed driver LibreHardwareMonitor uses). Click to open its official download page, install it, then reopen Horizon",
    "這個感測器在你的電腦上讀不到": "This sensor can't be read on your PC",
    "正在下載溫度感測元件 LibreHardwareMonitor（約 7MB，SHA256 校驗）…": "Downloading the LibreHardwareMonitor sensor files (~7MB, SHA256-checked)…", "Vulkan（NVIDIA / AMD / Intel 通用）": "Vulkan (NVIDIA / AMD / Intel)", "AMD HIP（ROCm）": "AMD HIP (ROCm)", "Intel SYCL（oneAPI）": "Intel SYCL (oneAPI)",
  });
  // 動態句式（順序有關）
  const EN_RX = [
    [/^已使用 (\d+)%$/, "Used $1%"],
    [/^已思考 (\d+)s$/, "Thought for $1s"],
    [/^運行中 · (.+) 上下文$/, "Running · $1 context"],
    [/^已退出（(.+)）$/, "Exited ($1)"],
    [/^已載入 · (\d+) 分後卸載$/, "Loaded · unloads in $1 min"],
    [/^已載入$/, "Loaded"],
    [/^第 (\d+) 輪 · 步驟 (\d+)$/, "Turn $1 · step $2"],
    [/^(\d+) 條 · (.+)$/, "$1 items · $2"],
    [/^☁ Qwen 想請教 (.+?)（(.+)）$/, "☁ Qwen wants to consult $1 ($2)"],
    [/^🖱 Qwen 想操作視窗「(.*)」$/, "🖱 Qwen wants to control the window \"$1\""],
    [/^程式 (.+) · 允許後可以截圖、點擊、打字（只限這個視窗）$/, "Program $1 · once allowed it can take screenshots, click and type (this window only)"],
    [/^將發送 (\d+) 字 · (.*)$/, (m, a, b) => `Will send ${a} chars · ${tr(b)}`],
    [/^已遮罩：(.*)$/, (m, a) => "Masked: " + toEn(a)],
    [/^Qwen 請 Codex 創作：(.*)$/s, "Qwen asked Codex to create: $1"],
    [/^Qwen 請求雲端協助：(.*)$/s, "Qwen asked the cloud for help: $1"],
    [/^Codex：執行命令 (.*)$/s, "Codex: running $1"],
    [/^Codex：生成圖片中…$/, "Codex: generating an image…"],
    [/^Codex：寫入檔案…$/, "Codex: writing files…"],
    [/^Codex：思考中…$/, "Codex: thinking…"],
    [/^視覺模組已載入（(\d+)s(，KV 快取已恢復)?）$/, (m, a, b) => `Vision module loaded (${a}s${b ? ", KV cache restored" : ""})`],
    [/^視覺模組已卸載（(\d+)s(，KV 快取已恢復)?）$/, (m, a, b) => `Vision module unloaded (${a}s${b ? ", KV cache restored" : ""})`],
    [/^Harness 正在壓縮第 (\S+) 輪（(.+) tokens）到 L2…$/, "Harness is compacting turns $1 ($2 tokens) into L2…"],
    [/^已壓縮第 (\S+) 輪：釋放 (.+) tokens → 摘要 #(\d+)（(.+) tokens），原文 #(\d+)$/, "Compacted turns $1: freed $2 tokens → summary #$3 ($4 tokens), original #$5"],
    [/^Harness：移出 (\d+) 段舊工具輸出（約 (.+) tokens）到 L2$/, "Harness: moved $1 old tool outputs (~$2 tokens) to L2"],
    [/^Harness：當前輪 (\d+) 段工具輸出移入 L2$/, "Harness: moved $1 tool outputs of this turn to L2"],
    [/^溫度守護：(.*)，暫停推理降溫（任務狀態已自動保存）…$/, (m, a) => `Thermal guard: ${tr(a)} — pausing to cool down (task state saved)…`],
    [/^溫度已回落（等待 (\d+) 秒），繼續任務$/, "Temperatures are back down (waited $1 s); resuming"],
    [/^輸出達到上限 (\d+) tokens 被截斷/, "Output hit the $1-token limit and was cut off (raise the output reserve or lower the thinking level)"],
    [/^已達單輪最大步數 (\d+)，暫停。/, "Reached the $1-step limit for one turn. Reply \"continue\" to keep going."],
    [/^刪除記憶 #(\d+)？$/, "Delete memory #$1?"],
    [/^刪除會話「(.*)」？L3 長期記憶不受影響。$/s, "Delete chat \"$1\"? L3 long-term memory is not affected."],
    [/^熔斷器：(\S+)(.*) · 今日 (\d+)\/(\d+) 次/, (m, a, b, c, d) => `Breaker: ${a}${b} · today ${c}/${d} calls`],
    [/^網路出口地區 (\S+) · 申報地區 (\S+)(.*)$/, (m, a, b, c) => `Egress region ${a} · declared ${b === "未填" ? "not set" : b}${c.replace(" 預檢", " preflight")}`],
    [/^思考強度：(.*)$/, (m, a) => "Thinking: " + tr(a)],
    [/^L1 預算：(.*)$/, "L1 budget: $1"],
    [/^(\d+K)(?: · 小批次|（最長）|（最快）)?$/, (m, a) => a + (m.includes("小批次") ? " · small batch" : m.includes("最長") ? " (longest)" : m.includes("最快") ? " (fastest)" : "")],
    [/^(正在用新設定重啟模型|已切換上下文)：(.*)$/, (m, a, b) => (a === "已切換上下文" ? "Context switched: " : "Restarting the model with the new setting: ") + tr(b)],
    [/^切換到 (.+) 會重啟模型（約 20 秒），目前的 KV 快取不會保留。繼續？$/, (m, a) => `Switching to ${tr(a)} restarts the model (about 20 s) and drops the current KV cache. Continue?`],
    [/^請求失敗：(.*)$/s, "Request failed: $1"],
    [/^失敗：(.*)$/s, "Failed: $1"],
    [/^指示 · (.*)$/, "Instructions · $1"],
    [/^來源：(.*)$/, "Source: $1"],
    [/^(.*)（點擊切換資料夾）$/s, "$1 (click to switch folder)"],
    [/^(.*)（點擊在檔案總管開啟）$/s, "$1 (click to open in Explorer)"],
    [/^(.*)\n點擊在檔案總管中開啟$/s, "$1\nClick to open in Explorer"],
    [/^(.+)（設定）$/, "$1 (configured)"],
    [/^(已保存|使用環境變數) (.*)$/, (m, a, b) => (a === "已保存" ? "Saved " : "Using environment variable ") + b],
    [/^⛔ (.*)$/s, (m, a) => "⛔ " + tr(a)],
    [/^登入狀態：(.*)$/, "Sign-in: $1"],
    [/^準備調用 (.+)…$/, "Preparing to call $1…"],
    [/^執行 (.+)…$/, "Running $1…"],
    [/^階段摘要 · 歸檔原文 · 工具輸出 · 已歸檔 (\d+) 條消息$/, "Stage summaries · archived turns · tool output · $1 messages archived"],
    [/^歷史預算 (\S+)，剩 (\S+)。超過 (\d+)% 時 Harness 會自動把最舊輪次壓縮進 L2。(?: 服務端窗口 (\S+)。)?$/,
      (m, a, b, c, d) => `History budget ${a}, ${b} left. Above ${c}%, Harness compacts the oldest turns into L2.` + (d ? ` Server window ${d}.` : "")],
    [/^(.+) 目前不可用：(.*)$/s, (m, a, b) => `${a} is unavailable: ${tr(b)}`],
  ];
  // 常用詞（句子沒有完整譯文時的兜底，長的先換）
  const EN_WORDS = [
    ["API金鑰", "API key"], ["AWS金鑰", "AWS key"], ["身分證號", "ID number"], ["手機號", "phone"], ["銀行卡號", "card number"],
    ["使用者名稱", "username"], ["私密路徑", "private path"], ["密碼", "password"], ["私鑰", "private key"],
    ["歷史預算", "History budget"], ["服務端窗口", "server window"], ["時 Harness 會自動把最舊輪次壓縮進 L2。", "Harness compacts the oldest turns into L2."],
    ["超過", "Above "], ["，剩", ", left "], ["。超過", ". Above "], ["生成", "Gen"], ["預填", "Prefill"], ["快取命中", "cache hit"],
    ["MTP 接受", "MTP accept"], ["首字", "TTFT"], ["已使用", "Used"], ["的工作區", "'s workspace"], ["秒", "s"],
    ["已停用", "Disabled"], ["熔斷中", "Breaker open"], ["限流", "Rate limited"], ["尚未申報實際所在地區（設定 → 雲端協作）", "Region not declared (Settings → Cloud collaboration)"],
    ["尚未完成預檢", "Preflight not done yet"], ["未安裝官方 SDK", "Official SDK not installed"], ["使用者", "user"], ["請自己處理這個問題", "handle it locally"],
    ["連線失敗", "Connection failed"], ["經代理連線失敗", "Connection via proxy failed"], ["未發現", "none"],
    ["、", ", "], ["，", ", "], ["。", ". "], ["：", ": "], ["（", " ("], ["）", ")"],
  ];
  function toEn(s) {
    const t = s.trim();
    if (!t) return s;
    if (EN[t] !== undefined) return s.replace(t, EN[t]);
    for (const [rx, rep] of EN_RX) if (rx.test(t)) return s.replace(t, t.replace(rx, rep));
    if (!/[㐀-鿿]/.test(t)) return s;
    let out = t;
    for (const [a, b] of EN_WORDS) if (out.includes(a)) out = out.split(a).join(b);
    return s.replace(t, out);
  }

  function tr(s) {
    if (lang === "zh-Hant" || !s || !/[㐀-鿿（）：，。、]/.test(s)) return s;
    return lang === "zh-Hans" ? toHans(s) : toEn(s);
  }

  /* ---------------- 套用到頁面 ---------------- */
  // 內容區域不翻譯：模型回答、使用者消息、思考過程、程式碼、檔名、會話標題、記憶內容等
  const SKIP = ".md, .bubble, .detail, pre, code, textarea, .sess .t, #sessionTitle, .qt, .mem .t, .mem-sub, .arg, .art, .land-row .nm, #envFolderName, #envFolderParent, #folderChipName, #envModel, #footModel, #metaModel, .group-h span, .audit, .approval pre, #tierL4";
  const done = new WeakMap();
  function translateText(node) {
    const p = node.parentElement;
    if (!p || p.closest(SKIP) || p.closest("script, style")) return;
    const v = node.nodeValue;
    if (done.get(node) === v) return;
    const out = tr(v);
    done.set(node, out);
    if (out !== v) node.nodeValue = out;
  }
  function translateAttrs(el) {
    if (el.closest && el.closest(".md, .bubble, pre")) return;
    for (const a of ["placeholder", "title", "aria-label"]) {
      const v = el.getAttribute && el.getAttribute(a);
      if (v && /[㐀-鿿]/.test(v)) {
        const key = "i18n_" + a;
        if (el[key] === v) continue;
        const out = tr(v);
        el[key] = out;
        if (out !== v) el.setAttribute(a, out);
      }
    }
  }
  function walk(root) {
    if (lang === "zh-Hant") return;
    if (root.nodeType === 3) return translateText(root);
    if (root.nodeType !== 1) return;
    translateAttrs(root);
    const it = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    let n;
    while ((n = it.nextNode())) n.nodeType === 3 ? translateText(n) : translateAttrs(n);
  }
  let observer = null;
  function start() {
    document.documentElement.lang = lang;
    document.documentElement.setAttribute("translate", "no");
    document.documentElement.classList.add("notranslate");
    walk(document.body);
    if (observer || lang === "zh-Hant") return;
    observer = new MutationObserver((muts) => {
      for (const m of muts) {
        if (m.type === "characterData") translateText(m.target);
        else if (m.type === "attributes") translateAttrs(m.target);
        else m.addedNodes.forEach(walk);
      }
    });
    observer.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["placeholder", "title"] });
  }
  function set(l) {
    if (!LANGS[l] || l === lang) return;
    localStorage.setItem("ha.lang", l);
    location.reload(); // 重新載入最乾淨：所有文字都從原文重新翻譯
  }
  // 原生對話框也翻譯
  const _confirm = window.confirm.bind(window), _prompt = window.prompt.bind(window);
  window.confirm = (m) => _confirm(tr(m));
  window.prompt = (m, d) => _prompt(tr(m), d);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  return { get lang() { return lang; }, LANGS, set, tr };
})();
