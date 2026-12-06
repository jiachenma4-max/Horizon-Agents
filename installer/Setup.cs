// Horizon Agents 安裝程式
//   1. 選安裝位置、所在地區（決定下載來源：中國大陸用國內鏡像）、要裝的元件；
//   2. 偵測電腦上已有的 Python（3.10+，需要 tkinter）和 Node.js（18+）：有就直接用，沒有就下載官方版本；
//   3. 解壓程式 → 建虛擬環境 .venv、安裝 Python 套件 → 調用 `python -m harness setup` 按顯卡下載 llama.cpp 並寫 config.json；
//   4. 建立捷徑，登記「應用程式與功能」裏的解除安裝項目（Uninstall.exe /uninstall）。
// 下載的檔案都會校驗：Python 安裝檔 → Authenticode 簽章（Python Software Foundation）；
// Node.js → 官方 SHASUMS256.txt + node.exe 的簽章（OpenJS Foundation）；llama.cpp → GitHub 提供的 SHA256。
// 編譯：installer\build.cmd（Windows 自帶的 .NET Framework csc.exe，C# 5）
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Horizon Agents Setup")]
[assembly: AssemblyProduct("Horizon Agents")]
[assembly: AssemblyVersion("0.2.0.0")]

// 介面語言：zh-Hant（繁體）/ zh-Hans（簡體）/ en。按 Windows 的顯示語言自動選，也可以用 /lang=zh-Hans 指定。
// 文字都以繁體寫在程式裏；簡體先換大陸用語（資料夾 → 文件夹…），再用 Windows 自帶的 LCMapStringEx 逐字轉換。
static class L
{
    public static readonly string Lang = DetectLang();
    public static bool Zh { get { return Lang != "en"; } }
    public static bool Hans { get { return Lang == "zh-Hans"; } }

    static string DetectLang()
    {
        foreach (string a in Environment.GetCommandLineArgs())
            if (a.StartsWith("/lang=", StringComparison.OrdinalIgnoreCase))
            {
                string v = a.Substring(6);
                if (v == "zh-Hant" || v == "zh-Hans" || v == "en") return v;
            }
        string n = CultureInfo.CurrentUICulture.Name;
        if (!n.StartsWith("zh", StringComparison.OrdinalIgnoreCase)) return "en";
        if (Regex.IsMatch(n, "Hant|-TW|-HK|-MO", RegexOptions.IgnoreCase)) return "zh-Hant";
        return "zh-Hans"; // zh-CN、zh-SG、zh-Hans-*
    }

    public static string T(string zh, string en) { return Lang == "en" ? en : Hans ? ToHans(zh) : zh; }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern int LCMapStringEx(string locale, uint flags, string src, int srcLen, StringBuilder dest, int destLen, IntPtr ver, IntPtr reserved, IntPtr sortHandle);
    const uint LCMAP_SIMPLIFIED_CHINESE = 0x02000000;

    // 大陸用語（長的在前）；和 ui/i18n.js 的 T2S_PHRASES 保持一致，另加安裝程式用到的詞
    static readonly string[] Phrases = {
        "解除安裝", "卸载", "應用程式與功能", "应用和功能", "應用程式", "应用", "開始選單", "开始菜单", "桌面捷徑", "桌面快捷方式", "捷徑", "快捷方式",
        "檔案總管", "文件资源管理器", "資料夾", "文件夹", "檔案", "文件", "設定", "设置", "預設", "默认", "介面", "界面", "程式碼", "代码",
        "程式", "程序", "網路", "网络", "記憶體", "内存", "硬碟", "硬盘", "伺服器", "服务器", "訊息", "消息", "螢幕", "屏幕", "影片", "视频",
        "使用者", "用户", "支援", "支持", "選單", "菜单", "搜尋", "搜索", "載入", "加载", "視窗", "窗口", "金鑰", "密钥", "儲存", "保存",
        "資訊", "信息", "專案", "项目", "快取", "缓存", "工作列", "任务栏", "系統匣", "系统托盘", "圖示", "图标", "指令", "命令", "登入", "登录",
        "連線", "连接", "數位簽章", "数字签名", "品質", "质量", "離線", "离线", "軟體", "软件", "硬體", "硬件", "驅動程式", "驱动程序", "範本", "模板",
        "變數", "变量", "參數", "参数", "頻寬", "带宽", "解析度", "分辨率", "稽核", "审计", "預檢", "预检", "開啟", "打开", "點擊", "点击",
        "線程", "线程", "元件", "组件", "顯示卡", "显卡", "顯存", "显存", "虛擬環境", "虚拟环境", "授權條款", "许可证条款", "數位", "数字",
        "內顯", "核显", "獨顯", "独显", "鏡像", "镜像", "校驗", "校验", "偵測", "检测", "建立", "创建",
    };

    public static string ToHans(string s)
    {
        if (string.IsNullOrEmpty(s)) return s;
        for (int i = 0; i < Phrases.Length; i += 2) s = s.Replace(Phrases[i], Phrases[i + 1]);
        try
        {
            StringBuilder sb = new StringBuilder(s.Length + 16);
            int n = LCMapStringEx("zh-CN", LCMAP_SIMPLIFIED_CHINESE, s, s.Length, sb, sb.Capacity, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
            return n > 0 ? sb.ToString(0, n) : s;
        }
        catch { return s; }
    }

    // 系統日誌、harness setup 的輸出等「原文是繁體」的動態文字
    public static string Text(string s) { return Hans ? ToHans(s) : s; }
}

static class Program
{
    public const string Version = "0.2.0";
    public const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\HorizonAgents";

    [STAThread]
    static int Main(string[] args)
    {
        ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | (SecurityProtocolType)768; // TLS 1.2 / 1.1
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Length > 0 && args[0].Equals("/uninstall", StringComparison.OrdinalIgnoreCase))
            return Uninstaller.Run();
        if (args.Length > 1 && args[0].Equals("/probe", StringComparison.OrdinalIgnoreCase))
            return Probe(args[1]);
        Application.Run(new Wizard());
        return 0;
    }

    // 診斷：只偵測和解析下載地址，不安裝、不下載大檔案。結果寫到指定檔案（回報問題時附上）
    static int Probe(string outFile)
    {
        File.WriteAllText(outFile, "", Encoding.UTF8);
        Action<string> w = delegate(string line) { File.AppendAllText(outFile, DateTime.Now.ToString("HH:mm:ss ") + line + Environment.NewLine, Encoding.UTF8); };
        string arch = Detect.Arch();
        w("arch: " + arch + " · lang: " + L.Lang + " · ui culture: " + CultureInfo.CurrentUICulture.Name);
        w("zh-Hans sample: " + L.ToHans("安裝 Horizon Agents：選擇安裝位置、所在地區和元件；建立桌面捷徑；解除安裝時可以保留資料夾裏的資料。數位簽章已驗證；顯示卡、記憶體、硬體偵測；下載來源：中國大陸鏡像（npmmirror、清華大學 PyPI）。"));
        foreach (Found f in Detect.Pythons()) w("python: " + f);
        w("python detection done");
        foreach (Found f in Detect.Nodes()) w("node: " + f);
        w("node detection done");
        foreach (Source s in new Source[] { Source.Official, Source.China })
        {
            try { w("python-url[" + s.Name + "]: " + Installer.ResolvePython(s, arch)[0]); } catch (Exception e) { w("python-url error: " + e.Message); }
            try { w("node-lts[" + s.Name + "]: " + Installer.ResolveNode(s, arch)); } catch (Exception e) { w("node-lts error: " + e.Message); }
        }
        w("done");
        return 0;
    }
}

// ------------------------------------------------------------------ 偵測已有的 Python / Node.js
class Found
{
    public string Path;
    public Version Ver;
    public override string ToString() { return Ver + "  " + Path; }
}

static class Detect
{
    public static string Arch()
    {
        string a = null;
        try
        {
            using (RegistryKey k = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"))
                if (k != null) a = k.GetValue("PROCESSOR_ARCHITECTURE") as string;
        }
        catch { }
        a = (a ?? Environment.GetEnvironmentVariable("PROCESSOR_ARCHITECTURE") ?? "AMD64").ToUpperInvariant();
        return a == "ARM64" ? "arm64" : "x64";
    }

    public static string RunCapture(string exe, string args, int timeoutMs)
    {
        try
        {
            ProcessStartInfo psi = new ProcessStartInfo(exe, args);
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            psi.RedirectStandardInput = true;
            psi.StandardOutputEncoding = Encoding.UTF8;
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            using (Process p = Process.Start(psi))
            {
                p.StandardInput.Close();
                StringBuilder sb = new StringBuilder();
                p.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) lock (sb) sb.AppendLine(e.Data); };
                p.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { };
                p.BeginOutputReadLine();
                p.BeginErrorReadLine();
                if (!p.WaitForExit(timeoutMs)) { try { p.Kill(); } catch { } return null; }
                p.WaitForExit();
                lock (sb) return p.ExitCode == 0 ? sb.ToString() : null;
            }
        }
        catch { return null; }
    }

    static void AddPathHits(List<string> c, string name)
    {
        foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
        {
            try
            {
                string d = dir.Trim().Trim('"');
                if (d.Length == 0 || d.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) >= 0) continue; // 微軟商店的跳轉存根
                string f = System.IO.Path.Combine(d, name);
                if (File.Exists(f)) c.Add(f);
            }
            catch { }
        }
    }

    // 找 3.10 以上、64 位、帶 tkinter / venv / ssl 的 Python。3.12 / 3.13 優先（第三方套件的輪檔最齊）
    public static List<Found> Pythons()
    {
        List<string> c = new List<string>();
        string py = RunCapture("py", "-0p", 8000);
        if (py != null)
            foreach (Match m in Regex.Matches(py, @"([A-Za-z]:\\[^\r\n*]+?python\.exe)", RegexOptions.IgnoreCase)) c.Add(m.Groups[1].Value.Trim());
        AddPathHits(c, "python.exe");
        foreach (RegistryKey hive in new RegistryKey[] { Registry.CurrentUser, Registry.LocalMachine })
        {
            try
            {
                using (RegistryKey core = hive.OpenSubKey(@"Software\Python\PythonCore"))
                {
                    if (core == null) continue;
                    foreach (string v in core.GetSubKeyNames())
                        using (RegistryKey ip = core.OpenSubKey(v + @"\InstallPath"))
                        {
                            if (ip == null) continue;
                            string exe = ip.GetValue("ExecutablePath") as string;
                            if (string.IsNullOrEmpty(exe) && ip.GetValue("") is string) exe = System.IO.Path.Combine((string)ip.GetValue(""), "python.exe");
                            if (!string.IsNullOrEmpty(exe)) c.Add(exe);
                        }
                }
            }
            catch { }
        }
        string la = Environment.GetEnvironmentVariable("LOCALAPPDATA") ?? "";
        string ad = Environment.GetEnvironmentVariable("APPDATA") ?? "";
        foreach (string pat in new string[] { System.IO.Path.Combine(la, @"Programs\Python"), System.IO.Path.Combine(ad, @"uv\python") })
        {
            try
            {
                foreach (string d in Directory.GetDirectories(pat))
                {
                    if (Regex.IsMatch(System.IO.Path.GetFileName(d), @"^cpython-\d+\.\d+-")) continue; // uv 的「次版本」別名目錄，和完整版本目錄是同一個
                    c.Add(System.IO.Path.Combine(d, "python.exe"));
                }
            }
            catch { }
        }
        List<Found> ok = new List<Found>();
        HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string p in c)
        {
            string full;
            try { full = System.IO.Path.GetFullPath(p); } catch { continue; }
            if (!File.Exists(full) || !seen.Add(full)) continue;
            string o = RunCapture(full, "-c \"import sys,ssl,venv,tkinter;print('.'.join(map(str,sys.version_info[:3])),sys.maxsize>2**32)\"", 20000);
            if (o == null) continue;
            string[] parts = o.Trim().Split(' ');
            Version v;
            if (parts.Length < 2 || parts[1] != "True" || !Version.TryParse(parts[0], out v)) continue;
            if (v < new Version(3, 10)) continue;
            Found f = new Found();
            f.Path = full;
            f.Ver = v;
            ok.Add(f);
        }
        ok.Sort(delegate(Found a, Found b)
        {
            int sa = (a.Ver.Minor == 12 || a.Ver.Minor == 13) ? 1 : 0, sb = (b.Ver.Minor == 12 || b.Ver.Minor == 13) ? 1 : 0;
            if (sa != sb) return sb - sa;
            return b.Ver.CompareTo(a.Ver);
        });
        return ok;
    }

    public static List<Found> Nodes()
    {
        List<string> c = new List<string>();
        AddPathHits(c, "node.exe");
        c.Add(System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), @"nodejs\node.exe"));
        try
        {
            using (RegistryKey k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Node.js"))
                if (k != null && k.GetValue("InstallPath") is string) c.Add(System.IO.Path.Combine((string)k.GetValue("InstallPath"), "node.exe"));
        }
        catch { }
        string nvm = Environment.GetEnvironmentVariable("NVM_SYMLINK");
        if (!string.IsNullOrEmpty(nvm)) c.Add(System.IO.Path.Combine(nvm, "node.exe"));
        List<Found> ok = new List<Found>();
        HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string p in c)
        {
            if (!File.Exists(p) || !seen.Add(System.IO.Path.GetFullPath(p))) continue;
            string o = RunCapture(p, "-v", 10000);
            Version v;
            if (o == null || !Version.TryParse(o.Trim().TrimStart('v'), out v) || v.Major < 18) continue;
            Found f = new Found();
            f.Path = System.IO.Path.GetFullPath(p);
            f.Ver = v;
            ok.Add(f);
        }
        ok.Sort(delegate(Found a, Found b) { return b.Ver.CompareTo(a.Ver); });
        return ok;
    }
}

// ------------------------------------------------------------------ 下載與校驗
static class Net
{
    public static string UA = "HorizonAgents-Setup/" + Program.Version;

    static HttpWebRequest Req(string url, string method)
    {
        HttpWebRequest r = (HttpWebRequest)WebRequest.Create(url);
        r.UserAgent = UA;
        r.Method = method;
        r.Timeout = 30000;
        r.ReadWriteTimeout = 60000;
        r.AllowAutoRedirect = true;
        return r;
    }

    public static string GetString(string url)
    {
        using (WebResponse resp = Req(url, "GET").GetResponse())
        using (StreamReader sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
            return sr.ReadToEnd();
    }

    public static bool Exists(string url)
    {
        try
        {
            using (HttpWebResponse r = (HttpWebResponse)Req(url, "HEAD").GetResponse())
                return (int)r.StatusCode < 400;
        }
        catch { return false; }
    }

    public static void Download(string url, string dest, Action<int, string> progress, string label)
    {
        using (WebResponse resp = Req(url, "GET").GetResponse())
        using (Stream s = resp.GetResponseStream())
        using (FileStream f = File.Create(dest))
        {
            long total = resp.ContentLength, done = 0;
            byte[] buf = new byte[1 << 16];
            int n;
            DateTime last = DateTime.MinValue;
            while ((n = s.Read(buf, 0, buf.Length)) > 0)
            {
                f.Write(buf, 0, n);
                done += n;
                if (total > 0 && (DateTime.Now - last).TotalMilliseconds > 300)
                {
                    last = DateTime.Now;
                    progress((int)(done * 100 / total), string.Format(L.T("下載 {0}：{1:0} / {2:0} MB", "Downloading {0}: {1:0} / {2:0} MB"), label, done / 1048576.0, total / 1048576.0));
                }
            }
        }
    }

    public static string Sha256(string file)
    {
        using (SHA256 h = SHA256.Create())
        using (FileStream f = File.OpenRead(file))
            return BitConverter.ToString(h.ComputeHash(f)).Replace("-", "").ToLowerInvariant();
    }
}

static class Trust
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct WFile { public uint cbStruct; public string path; public IntPtr hFile; public IntPtr known; }

    [StructLayout(LayoutKind.Sequential)]
    struct Data
    {
        public uint cbStruct; public IntPtr policy; public IntPtr sip; public uint ui; public uint revocation; public uint choice;
        public IntPtr file; public uint stateAction; public IntPtr state; public IntPtr url; public uint provFlags; public uint context; public IntPtr settings;
    }

    [DllImport("wintrust.dll", CharSet = CharSet.Unicode)]
    static extern int WinVerifyTrust(IntPtr hwnd, [MarshalAs(UnmanagedType.LPStruct)] Guid action, ref Data data);

    static readonly Guid GenericVerifyV2 = new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");

    // 簽章有效（Windows 信任鏈驗證通過），而且簽署者名稱包含 subject
    public static bool SignedBy(string file, string subject)
    {
        WFile fi = new WFile();
        fi.cbStruct = (uint)Marshal.SizeOf(typeof(WFile));
        fi.path = file;
        IntPtr pfi = Marshal.AllocHGlobal(Marshal.SizeOf(fi));
        try
        {
            Marshal.StructureToPtr(fi, pfi, false);
            Data d = new Data();
            d.cbStruct = (uint)Marshal.SizeOf(typeof(Data));
            d.ui = 2;      // WTD_UI_NONE
            d.choice = 1;  // WTD_CHOICE_FILE
            d.file = pfi;
            if (WinVerifyTrust(IntPtr.Zero, GenericVerifyV2, ref d) != 0) return false;
            X509Certificate c = X509Certificate.CreateFromSignedFile(file);
            return c.Subject.IndexOf(subject, StringComparison.OrdinalIgnoreCase) >= 0;
        }
        catch { return false; }
        finally { Marshal.FreeHGlobal(pfi); }
    }
}

// ------------------------------------------------------------------ 地區與下載來源
class Area
{
    public string Code, Name;
    public Area(string c, string zh, string en) { Code = c; Name = L.T(zh, en) + " (" + c + ")"; }
    public override string ToString() { return Name; }

    public static Area[] All = {
        new Area("TW", "台灣", "Taiwan"), new Area("HK", "香港", "Hong Kong"), new Area("MO", "澳門", "Macao"),
        new Area("CN", "中國大陸", "Mainland China"), new Area("JP", "日本", "Japan"), new Area("KR", "韓國", "Korea"),
        new Area("SG", "新加坡", "Singapore"), new Area("MY", "馬來西亞", "Malaysia"), new Area("TH", "泰國", "Thailand"),
        new Area("VN", "越南", "Vietnam"), new Area("PH", "菲律賓", "Philippines"), new Area("ID", "印尼", "Indonesia"),
        new Area("IN", "印度", "India"), new Area("AU", "澳洲", "Australia"), new Area("NZ", "紐西蘭", "New Zealand"),
        new Area("US", "美國", "United States"), new Area("CA", "加拿大", "Canada"), new Area("GB", "英國", "United Kingdom"),
        new Area("DE", "德國", "Germany"), new Area("FR", "法國", "France"), new Area("NL", "荷蘭", "Netherlands"),
        new Area("ES", "西班牙", "Spain"), new Area("IT", "義大利", "Italy"), new Area("BR", "巴西", "Brazil"),
        new Area("OTHER", "其他（自己填代碼）", "Other (enter code)"),
    };
}

class Source
{
    public string Name, Python, Node, Pip;
    public Source(string name, string py, string node, string pip) { Name = name; Python = py; Node = node; Pip = pip; }
    public override string ToString() { return Name; }

    public static Source Official = new Source(L.T("官方來源（python.org、nodejs.org、PyPI）", "Official (python.org, nodejs.org, PyPI)"),
        "https://www.python.org/ftp/python/", "https://nodejs.org/dist/", "");
    public static Source China = new Source(L.T("中國大陸鏡像（npmmirror、清華大學 PyPI）", "Mainland China mirrors (npmmirror, Tsinghua PyPI)"),
        "https://registry.npmmirror.com/-/binary/python/", "https://npmmirror.com/mirrors/node/", "https://pypi.tuna.tsinghua.edu.cn/simple");
}

// ------------------------------------------------------------------ 安裝步驟
class Options
{
    public string Dir, Area;
    public Source Src;
    public Found Python;        // null = 下載
    public bool Node;           // 要不要 Node.js
    public Found NodeFound;     // null 且 Node = true → 下載
    public bool Llama, Docs, Cloud, Desktop, Sensors;
}

class Installer
{
    readonly Options o;
    readonly Action<string> log;
    readonly Action<int, string> progress;
    readonly string arch = Detect.Arch();

    public Installer(Options opt, Action<string> logFn, Action<int, string> progressFn) { o = opt; log = logFn; progress = progressFn; }

    string Rt(string sub) { return Path.Combine(o.Dir, Path.Combine("runtime", sub)); }

    public void Run()
    {
        Directory.CreateDirectory(o.Dir);
        StopRunning();
        Step(L.T("解壓程式檔案…", "Unpacking program files…"));
        ExtractPayload();

        string py = o.Python != null ? o.Python.Path : InstallPython();
        log(L.T("Python：", "Python: ") + py);
        string node = null;
        if (o.Node) node = o.NodeFound != null ? Path.GetDirectoryName(o.NodeFound.Path) : InstallNode();
        if (node != null) log(L.T("Node.js：", "Node.js: ") + node);

        string venv = Path.Combine(o.Dir, ".venv");
        string vpy = Path.Combine(venv, @"Scripts\python.exe");
        if (!File.Exists(vpy))
        {
            Step(L.T("建立 Python 虛擬環境 .venv…", "Creating the Python virtual environment .venv…"));
            Exec(py, "-m venv \"" + venv + "\"", o.Dir, true);
        }
        List<string> req = new List<string>();
        if (o.Docs) req.Add("-r requirements.txt");
        if (o.Cloud) req.Add("-r requirements-cloud.txt");
        if (req.Count > 0)
        {
            Step(L.T("安裝 Python 套件（文件解析 / 雲端顧問）…", "Installing Python packages (documents / cloud advisors)…"));
            string idx = string.IsNullOrEmpty(o.Src.Pip) ? "" : " -i " + o.Src.Pip;
            Exec(vpy, "-m pip install --disable-pip-version-check --upgrade " + string.Join(" ", req.ToArray()) + idx, o.Dir, true);
        }

        Step(L.T("偵測硬體、下載對應顯卡的 llama.cpp、寫入設定…", "Detecting hardware, downloading llama.cpp for your GPU, writing settings…"));
        // --lang：讓 Horizon 第一次打開時用和安裝程式一樣的語言
        string args = "-u -m harness setup --region " + o.Area + " --lang " + L.Lang + " --llama " + (o.Llama ? "auto" : "skip") + " --sensors " + (o.Sensors ? "auto" : "skip");
        if (Exec(vpy, args, o.Dir, false) != 0)
            log(L.T("⚠ 首次設定沒有全部完成，打開 Horizon 後會顯示設定頁，可以在那裏補上。", "⚠ Setup did not finish completely. Horizon will show its setup page on first start so you can finish there."));

        Step(L.T("建立捷徑和解除安裝資訊…", "Creating shortcuts and uninstall information…"));
        string exe = Path.Combine(o.Dir, "Horizon.exe");
        string uninst = Path.Combine(o.Dir, "Uninstall.exe");
        try { File.Copy(Assembly.GetExecutingAssembly().Location, uninst, true); } catch (Exception e) { log(e.Message); }
        try
        {
            AppIdentity.WriteShortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Horizon Agents.lnk"), exe, o.Dir);
            if (o.Desktop)
                AppIdentity.WriteShortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Horizon Agents.lnk"), exe, o.Dir);
        }
        catch (Exception e) { log(L.T("建立捷徑失敗：", "Could not create shortcuts: ") + e.Message); }
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Program.UninstallKey))
        {
            k.SetValue("DisplayName", "Horizon Agents");
            k.SetValue("DisplayVersion", Program.Version);
            k.SetValue("Publisher", "Horizon Agents contributors");
            k.SetValue("InstallLocation", o.Dir);
            k.SetValue("DisplayIcon", exe);
            k.SetValue("UninstallString", "\"" + uninst + "\" /uninstall");
            k.SetValue("URLInfoAbout", "https://www.gnu.org/licenses/gpl-3.0.html");
            k.SetValue("NoModify", 1, RegistryValueKind.DWord);
            k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
        progress(100, L.T("完成", "Done"));
    }

    void Step(string s) { log(""); log("▶ " + s); progress(-1, s); }

    // 升級安裝時先關掉正在運行的 Horizon（否則 Horizon.exe 被佔用，無法覆蓋）
    void StopRunning()
    {
        try
        {
            using (WebClient wc = new WebClient())
            {
                wc.Proxy = null;
                wc.Headers[HttpRequestHeader.ContentType] = "application/json";
                wc.UploadString("http://127.0.0.1:8765/api/shutdown", "{\"stop_model\": true}");
            }
            log(L.T("已關閉正在運行的 Horizon", "Closed the running Horizon"));
            Thread.Sleep(1500);
        }
        catch { }
        foreach (string name in new string[] { "Horizon", "llama-server" })
            foreach (Process p in Process.GetProcessesByName(name))
            {
                try { if (p.MainModule.FileName.StartsWith(o.Dir, StringComparison.OrdinalIgnoreCase)) { p.Kill(); p.WaitForExit(5000); } } catch { }
            }
    }

    void ExtractPayload()
    {
        string root = Path.GetFullPath(o.Dir).TrimEnd('\\') + "\\";
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using (ZipArchive z = new ZipArchive(s, ZipArchiveMode.Read))
        {
            int i = 0;
            foreach (ZipArchiveEntry e in z.Entries)
            {
                i++;
                if (e.FullName.EndsWith("/")) continue;
                string dest = Path.GetFullPath(Path.Combine(root, e.FullName.Replace('/', '\\')));
                if (!dest.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new Exception("unsafe path in payload: " + e.FullName);
                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                using (Stream src = e.Open())
                using (FileStream f = File.Create(dest))
                    src.CopyTo(f);
                if (i % 20 == 0) progress(i * 100 / z.Entries.Count, L.T("解壓 ", "Unpacking ") + e.FullName);
            }
            log(string.Format(L.T("已解壓 {0} 個檔案到 {1}", "Unpacked {0} files to {1}"), z.Entries.Count, o.Dir));
        }
    }

    public static string[] ResolvePython(Source src, string arch)
    {
        string listing = Net.GetString(src.Python);
        List<Version> vers = new List<Version>();
        foreach (Match m in Regex.Matches(listing, @"\b3\.(1[23])\.(\d+)/"))
        {
            Version v = new Version(3, int.Parse(m.Groups[1].Value), int.Parse(m.Groups[2].Value));
            if (!vers.Contains(v)) vers.Add(v);
        }
        vers.Sort(delegate(Version a, Version b) { return b.CompareTo(a); });
        foreach (Version v in vers)
        {
            string u = src.Python + v + "/python-" + v + (arch == "arm64" ? "-arm64.exe" : "-amd64.exe");
            if (Net.Exists(u)) return new string[] { u, v.ToString() };
        }
        throw new Exception(L.T("在下載來源裏找不到 Python 3.12 / 3.13 的 Windows 安裝檔", "No Python 3.12 / 3.13 Windows installer found at the download source"));
    }

    public static string ResolveNode(Source src, string arch)
    {
        JavaScriptSerializer js = new JavaScriptSerializer();
        js.MaxJsonLength = int.MaxValue;
        object[] idx = js.DeserializeObject(Net.GetString(src.Node + "index.json")) as object[];
        if (idx == null) throw new Exception("index.json");
        string key = "win-" + arch + "-zip";
        foreach (object e in idx)
        {
            Dictionary<string, object> d = e as Dictionary<string, object>;
            if (d == null || d["lts"] is bool) continue; // 非 LTS 的 lts 欄位是 false
            System.Collections.IList files = d["files"] as System.Collections.IList;
            if (files != null && files.Contains(key)) return (string)d["version"];
        }
        throw new Exception(L.T("找不到適合這台電腦的 Node.js LTS", "No suitable Node.js LTS found"));
    }

    // Python：在來源的版本目錄裏找 3.13.x / 3.12.x 最新、而且有 Windows 安裝檔的版本（純安全修補版只有原始碼）
    string InstallPython()
    {
        Step(L.T("沒有找到可用的 Python，下載官方安裝檔…", "No usable Python found, downloading the official installer…"));
        string target = Rt("python");
        string exe = Path.Combine(target, "python.exe");
        if (File.Exists(exe)) return exe;
        string[] r = ResolvePython(o.Src, arch);
        string url = r[0], ver = r[1];
        string inst = Rt("python-" + ver + "-installer.exe");
        Directory.CreateDirectory(Path.GetDirectoryName(inst));
        Net.Download(url, inst, progress, "Python " + ver);
        if (!Trust.SignedBy(inst, "Python Software Foundation"))
        {
            File.Delete(inst);
            throw new Exception(L.T("Python 安裝檔的數位簽章驗證失敗，已刪除", "The Python installer's signature check failed; it was deleted"));
        }
        log(L.T("數位簽章已驗證：Python Software Foundation", "Signature verified: Python Software Foundation"));
        Step(L.T("安裝 Python ", "Installing Python ") + ver + L.T("（只給 Horizon 用，不改 PATH、不關聯檔案）…", " (for Horizon only: no PATH change, no file associations)…"));
        Exec(inst, "/quiet InstallAllUsers=0 TargetDir=\"" + target + "\" Include_launcher=0 InstallLauncherAllUsers=0 Include_test=0 Include_doc=0 Include_dev=0 PrependPath=0 Shortcuts=0 AssociateFiles=0", o.Dir, true);
        if (!File.Exists(exe)) throw new Exception(L.T("Python 安裝後找不到 python.exe", "python.exe missing after installing Python"));
        return exe;
    }

    // Node.js：最新的 LTS，可攜式 zip 解壓到 runtime\node（不需要管理員權限，不改系統 PATH；Horizon 啟動時自己加進 PATH）
    string InstallNode()
    {
        Step(L.T("沒有找到 Node.js 18+，下載官方 LTS 版本…", "No Node.js 18+ found, downloading the official LTS…"));
        string target = Rt("node");
        if (File.Exists(Path.Combine(target, "node.exe"))) return target;
        string ver = ResolveNode(o.Src, arch);
        string name = "node-" + ver + "-win-" + arch;
        string zip = Rt(name + ".zip");
        Directory.CreateDirectory(Path.GetDirectoryName(zip));
        Net.Download(o.Src.Node + ver + "/" + name + ".zip", zip, progress, "Node.js " + ver);
        string sums = null;
        try { sums = Net.GetString("https://nodejs.org/dist/" + ver + "/SHASUMS256.txt"); } catch { }
        if (sums == null) sums = Net.GetString(o.Src.Node + ver + "/SHASUMS256.txt");
        Match m = Regex.Match(sums, @"([0-9a-f]{64})\s+" + Regex.Escape(name + ".zip"));
        if (!m.Success || m.Groups[1].Value != Net.Sha256(zip))
        {
            File.Delete(zip);
            throw new Exception(L.T("Node.js 的 SHA256 校驗失敗，已刪除", "Node.js SHA256 check failed; the file was deleted"));
        }
        log(L.T("SHA256 已校驗（SHASUMS256.txt）", "SHA256 verified (SHASUMS256.txt)"));
        string tmp = target + ".tmp";
        if (Directory.Exists(tmp)) Directory.Delete(tmp, true);
        ZipFileExtract(zip, tmp);
        Directory.Move(Path.Combine(tmp, name), target);
        Directory.Delete(tmp, true);
        File.Delete(zip);
        if (!Trust.SignedBy(Path.Combine(target, "node.exe"), "OpenJS Foundation"))
            log(L.T("⚠ node.exe 的數位簽章無法驗證（SHA256 已通過）", "⚠ Could not verify node.exe's signature (SHA256 passed)"));
        return target;
    }

    static void ZipFileExtract(string zip, string dest)
    {
        string root = Path.GetFullPath(dest).TrimEnd('\\') + "\\";
        using (ZipArchive z = new ZipArchive(File.OpenRead(zip), ZipArchiveMode.Read))
            foreach (ZipArchiveEntry e in z.Entries)
            {
                string p = Path.GetFullPath(Path.Combine(root, e.FullName.Replace('/', '\\')));
                if (!p.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new Exception("unsafe path: " + e.FullName);
                if (e.FullName.EndsWith("/")) { Directory.CreateDirectory(p); continue; }
                Directory.CreateDirectory(Path.GetDirectoryName(p));
                using (Stream s = e.Open())
                using (FileStream f = File.Create(p))
                    s.CopyTo(f);
            }
    }

    int Exec(string exe, string args, string cwd, bool mustSucceed)
    {
        log("$ " + Path.GetFileName(exe) + " " + args);
        ProcessStartInfo psi = new ProcessStartInfo(exe, args);
        psi.WorkingDirectory = cwd;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.RedirectStandardOutput = true;
        psi.RedirectStandardError = true;
        psi.StandardOutputEncoding = Encoding.UTF8;
        psi.StandardErrorEncoding = Encoding.UTF8;
        psi.EnvironmentVariables["PYTHONUTF8"] = "1";
        psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        psi.EnvironmentVariables["PIP_NO_INPUT"] = "1";
        using (Process p = new Process())
        {
            p.StartInfo = psi;
            p.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Line(e.Data); };
            p.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Line(e.Data); };
            p.Start();
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            p.WaitForExit();
            if (mustSucceed && p.ExitCode != 0)
                throw new Exception(string.Format(L.T("{0} 失敗（結束碼 {1}）", "{0} failed (exit code {1})"), Path.GetFileName(exe), p.ExitCode));
            return p.ExitCode;
        }
    }

    // harness setup 的下載進度行（[ 42%] 下載 …）只更新進度條，不刷屏
    void Line(string s)
    {
        Match m = Regex.Match(s, @"^\[\s*(\d+)%\]\s*(.*)$");
        if (m.Success) { progress(int.Parse(m.Groups[1].Value), L.Text(m.Groups[2].Value)); return; }
        log(L.Text(s));
    }
}

// ------------------------------------------------------------------ 精靈視窗
class Wizard : Form
{
    Panel[] pages;
    int page;
    Button back, next, cancel;
    TextBox dir, regionOther, logBox;
    ComboBox region, source, pyCombo;
    CheckBox cPy, cNode, cLlama, cDocs, cCloud, cSensors, cDesk, cLaunch;
    Label pyStatus, nodeStatus, space, stepLabel;
    ProgressBar bar;
    List<Found> pythons = new List<Found>(), nodes = new List<Found>();
    bool detecting = true, installing, done;

    public Wizard()
    {
        Text = L.T("安裝 Horizon Agents ", "Install Horizon Agents ") + Program.Version;
        Font = new Font(L.Hans ? "Microsoft YaHei UI" : L.Zh ? "Microsoft JhengHei UI" : "Segoe UI", 9.5f);
        ClientSize = new Size(680, 520);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

        pages = new Panel[] { Welcome(), Choose(), Progress(), Finish() };
        foreach (Panel p in pages) { p.SetBounds(0, 0, 680, 460); p.Visible = false; Controls.Add(p); }
        back = Btn(L.T("< 上一步", "< Back"), 380);
        next = Btn(L.T("下一步 >", "Next >"), 478);
        cancel = Btn(L.T("取消", "Cancel"), 576);
        back.Click += delegate { ShowPage(page - 1); };
        next.Click += delegate { Next(); };
        cancel.Click += delegate { Close(); };
        AcceptButton = next;
        ShowPage(0);
        Thread t = new Thread(DetectAll);
        t.IsBackground = true;
        t.Start();
    }

    Button Btn(string text, int x)
    {
        Button b = new Button();
        b.Text = text;
        b.SetBounds(x, 474, 92, 30);
        Controls.Add(b);
        return b;
    }

    Label Lbl(Control parent, string text, int x, int y, int w, int h, bool bold)
    {
        Label l = new Label();
        l.Text = text;
        l.SetBounds(x, y, w, h);
        if (bold) l.Font = new Font(Font, FontStyle.Bold);
        parent.Controls.Add(l);
        return l;
    }

    static CheckBox Chk(Control parent, string text, int x, int y, int w, bool on)
    {
        CheckBox c = new CheckBox();
        c.Text = text;
        c.Checked = on;
        c.SetBounds(x, y, w, 24);
        parent.Controls.Add(c);
        return c;
    }

    Panel Welcome()
    {
        Panel p = new Panel();
        Label h = Lbl(p, "Horizon Agents", 28, 24, 400, 34, false);
        h.Font = new Font(Font.FontFamily, 16f, FontStyle.Bold);
        // 語言切換：換了就用新語言重新打開安裝程式（所有頁面都是開啟時按語言建好的）
        ComboBox lang = new ComboBox();
        lang.DropDownStyle = ComboBoxStyle.DropDownList;
        lang.Items.AddRange(new object[] { "繁體中文", "简体中文", "English" });
        string[] codes = { "zh-Hant", "zh-Hans", "en" };
        lang.SelectedIndex = Array.IndexOf(codes, L.Lang);
        lang.SetBounds(520, 28, 132, 24);
        lang.SelectedIndexChanged += delegate
        {
            string c = codes[lang.SelectedIndex];
            if (c == L.Lang) return;
            try { Process.Start(Application.ExecutablePath, "/lang=" + c); } catch { return; }
            Environment.Exit(0);
        };
        p.Controls.Add(lang);
        Lbl(p, L.T(
            "為 Qwen4-35B-A3B 專門適配的本地 AI 智能體：四級記憶、虛擬上下文調度、本機執行、溫度守護，介面仿 Claude Code。\r\n\r\n" +
            "安裝程式會：\r\n" +
            "  • 偵測電腦上已有的 Python 和 Node.js，有就直接用，沒有就下載官方版本；\r\n" +
            "  • 偵測 CPU（Intel / AMD / ARM）和顯示卡（NVIDIA / AMD / Intel），下載對應的 llama.cpp 推理引擎；\r\n" +
            "  • 按顯存和記憶體推算上下文長度、線程數等參數。\r\n\r\n" +
            "模型（Qwen4-35B-A3B，約 31GB）：電腦上已有的會自動找到；沒有的話，第一次打開時可以在設定頁直接下載（可續傳、逐檔校驗）。建議顯存 + 記憶體合計至少 48GB。\r\n\r\n" +
            "Horizon Agents 是自由軟體，以 GNU 通用公共授權條款第 3 版（GPL-3.0）發佈，不提供任何擔保。完整條款見安裝目錄裏的 LICENSE；用到的第三方軟體見 THIRD_PARTY_NOTICES.md。",
            "A local AI agent built specifically for Qwen4-35B-A3B: four-tier memory, virtual context scheduling, local execution and a thermal guard, with a Claude Code-style interface.\r\n\r\n" +
            "This setup will:\r\n" +
            "  • use the Python and Node.js already on this PC, or download the official versions;\r\n" +
            "  • detect your CPU (Intel / AMD / ARM) and GPU (NVIDIA / AMD / Intel) and download the matching llama.cpp build;\r\n" +
            "  • size the context length, thread count and other settings from your VRAM and RAM.\r\n\r\n" +
            "The model (Qwen4-35B-A3B, about 31GB) is found automatically if it's already on this PC; otherwise download it from the setup page on first start (resumable, SHA256-checked). VRAM + RAM of at least 48GB is recommended.\r\n\r\n" +
            "Horizon Agents is free software under the GNU General Public License v3 (GPL-3.0), with NO WARRANTY. See LICENSE in the install folder, and THIRD_PARTY_NOTICES.md for third-party software."),
            28, 70, 620, 380, false);
        return p;
    }

    Panel Choose()
    {
        Panel p = new Panel();
        int y = 16;
        Lbl(p, L.T("安裝位置", "Install location"), 24, y, 300, 20, true);
        dir = new TextBox();
        dir.SetBounds(24, y + 22, 520, 24);
        dir.Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Horizon Agents");
        string prev = null;
        try { using (RegistryKey k = Registry.CurrentUser.OpenSubKey(Program.UninstallKey)) if (k != null) prev = k.GetValue("InstallLocation") as string; } catch { }
        if (!string.IsNullOrEmpty(prev)) dir.Text = prev;
        dir.TextChanged += delegate { UpdateSpace(); };
        p.Controls.Add(dir);
        Button br = new Button();
        br.Text = L.T("瀏覽…", "Browse…");
        br.SetBounds(552, y + 21, 100, 26);
        br.Click += delegate
        {
            using (FolderBrowserDialog f = new FolderBrowserDialog())
            {
                f.SelectedPath = Directory.Exists(dir.Text) ? dir.Text : "";
                if (f.ShowDialog(this) == DialogResult.OK)
                    dir.Text = f.SelectedPath.EndsWith("Horizon Agents", StringComparison.OrdinalIgnoreCase) ? f.SelectedPath : Path.Combine(f.SelectedPath, "Horizon Agents");
            }
        };
        p.Controls.Add(br);
        space = Lbl(p, "", 24, y + 50, 620, 20, false);
        space.ForeColor = Color.DimGray;

        y = 100;
        Lbl(p, L.T("所在地區", "Region"), 24, y, 300, 20, true);
        region = new ComboBox();
        region.DropDownStyle = ComboBoxStyle.DropDownList;
        region.SetBounds(24, y + 22, 250, 24);
        region.Items.AddRange(Area.All);
        p.Controls.Add(region);
        regionOther = new TextBox();
        regionOther.SetBounds(282, y + 22, 60, 24);
        regionOther.MaxLength = 2;
        regionOther.CharacterCasing = CharacterCasing.Upper;
        regionOther.Visible = false;
        p.Controls.Add(regionOther);
        source = new ComboBox();
        source.DropDownStyle = ComboBoxStyle.DropDownList;
        source.SetBounds(350, y + 22, 302, 24);
        source.Items.Add(Source.Official);
        source.Items.Add(Source.China);
        p.Controls.Add(source);
        Lbl(p, L.T("下載來源", "Download source"), 350, y, 300, 20, true);
        region.SelectedIndexChanged += delegate
        {
            Area r = region.SelectedItem as Area;
            regionOther.Visible = r != null && r.Code == "OTHER";
            source.SelectedItem = r != null && r.Code == "CN" ? Source.China : Source.Official;
        };
        string cur = "";
        try { cur = RegionInfo.CurrentRegion.TwoLetterISORegionName.ToUpperInvariant(); } catch { }
        int sel = Array.FindIndex(Area.All, delegate(Area r) { return r.Code == cur; });
        region.SelectedIndex = sel >= 0 ? sel : Area.All.Length - 1;
        if (sel < 0 && cur.Length == 2) regionOther.Text = cur;
        Label rn = Lbl(p, L.T("地區用於選擇下載來源和雲端顧問的地區策略，只保存在本機。", "Used to pick download mirrors and for the cloud-advisor region policy; stored only on this PC."), 24, y + 50, 628, 20, false);
        rn.ForeColor = Color.DimGray;

        y = 180;
        Lbl(p, L.T("元件", "Components"), 24, y, 300, 20, true);
        cPy = Chk(p, L.T("Python 3.10+（必需）", "Python 3.10+ (required)"), 24, y + 24, 300, true);
        cPy.Enabled = false;
        pyCombo = new ComboBox();
        pyCombo.DropDownStyle = ComboBoxStyle.DropDownList;
        pyCombo.SetBounds(330, y + 22, 322, 24);
        p.Controls.Add(pyCombo);
        pyStatus = Lbl(p, L.T("偵測中…", "Detecting…"), 44, y + 48, 610, 20, false);
        pyStatus.ForeColor = Color.DimGray;
        cNode = Chk(p, L.T("Node.js 18+（可選：Codex CLI 和本機執行 node / npx 需要）", "Node.js 18+ (optional: for Codex CLI and running node / npx)"), 24, y + 72, 620, true);
        nodeStatus = Lbl(p, L.T("偵測中…", "Detecting…"), 44, y + 96, 610, 20, false);
        nodeStatus.ForeColor = Color.DimGray;
        cLlama = Chk(p, L.T("llama.cpp 推理引擎（按顯卡自動選 CUDA / Vulkan / HIP / SYCL / CPU 版）", "llama.cpp engine (CUDA / Vulkan / HIP / SYCL / CPU picked from your GPU)"), 24, y + 120, 620, true);
        cDocs = Chk(p, L.T("文件解析套件：PDF / Word / Excel / PowerPoint", "Document readers: PDF / Word / Excel / PowerPoint"), 24, y + 144, 620, true);
        cCloud = Chk(p, L.T("雲端顧問套件：Anthropic / OpenAI SDK（可選）", "Cloud advisor SDKs: Anthropic / OpenAI (optional)"), 24, y + 168, 620, false);
        cSensors = Chk(p, L.T("溫度感測元件：LibreHardwareMonitor（MPL-2.0，約 7MB；讀 CPU、AMD / Intel 顯卡、SSD 溫度）",
                              "Temperature sensors: LibreHardwareMonitor (MPL-2.0, ~7MB; CPU, AMD / Intel GPU, SSD temperatures)"), 24, y + 192, 620, true);
        cDesk = Chk(p, L.T("建立桌面捷徑", "Create a desktop shortcut"), 24, y + 216, 620, true);
        UpdateSpace();
        return p;
    }

    Panel Progress()
    {
        Panel p = new Panel();
        stepLabel = Lbl(p, L.T("準備中…", "Preparing…"), 24, 18, 630, 22, true);
        bar = new ProgressBar();
        bar.SetBounds(24, 46, 630, 20);
        p.Controls.Add(bar);
        logBox = new TextBox();
        logBox.Multiline = true;
        logBox.ReadOnly = true;
        logBox.ScrollBars = ScrollBars.Vertical;
        logBox.Font = new Font("Consolas", 9f);
        logBox.SetBounds(24, 76, 630, 370);
        p.Controls.Add(logBox);
        return p;
    }

    Panel Finish()
    {
        Panel p = new Panel();
        Label h = Lbl(p, L.T("安裝完成", "Installation complete"), 28, 24, 600, 34, false);
        h.Font = new Font(Font.FontFamily, 16f, FontStyle.Bold);
        Lbl(p, L.T(
            "第一次打開時，Horizon 會顯示「硬體與模型設定」頁：確認推理引擎，確認找到的 Qwen4-35B-A3B 模型；還沒有的話，在同一頁按「下載模型」（約 31GB，可暫停、續傳）。\r\n\r\n" +
            "之後雙擊桌面或開始選單裏的 Horizon Agents 就能使用。解除安裝：Windows「設定 → 應用程式」，或執行安裝目錄裏的 Uninstall.exe（你的對話和記憶可以選擇保留）。",
            "On first start Horizon shows its \"Hardware & model setup\" page: confirm the inference engine and check the Qwen4-35B-A3B model it found; if you don't have it yet, use *Download the model* on the same page (about 31GB, pause and resume any time).\r\n\r\n" +
            "After that, open Horizon Agents from the desktop or Start menu. To uninstall: Windows Settings → Apps, or run Uninstall.exe in the install folder (you can keep your chats and memories)."),
            28, 70, 620, 160, false);
        cLaunch = Chk(p, L.T("現在啟動 Horizon Agents", "Start Horizon Agents now"), 28, 240, 400, true);
        return p;
    }

    void UpdateSpace()
    {
        try
        {
            DriveInfo d = new DriveInfo(Path.GetPathRoot(Path.GetFullPath(dir.Text)));
            space.Text = string.Format(L.T("需要約 2 GB（不含模型權重 33 GB）；{0} 可用空間：{1:0.0} GB", "Needs about 2 GB (model weights, 33 GB, not included); free on {0}: {1:0.0} GB"), d.Name, d.AvailableFreeSpace / 1073741824.0);
        }
        catch { space.Text = ""; }
    }

    void DetectAll()
    {
        pythons = Detect.Pythons();
        nodes = Detect.Nodes();
        BeginInvoke((MethodInvoker)delegate
        {
            detecting = false;
            foreach (Found f in pythons) pyCombo.Items.Add(f);
            pyCombo.Items.Add(L.T("下載官方 Python（只給 Horizon 用）", "Download official Python (for Horizon only)"));
            pyCombo.SelectedIndex = 0;
            pyStatus.Text = pythons.Count > 0
                ? string.Format(L.T("找到 {0} 個可用的 Python，將直接使用所選的一個（Horizon 會在安裝目錄建立自己的虛擬環境，不影響它）", "Found {0} usable Python install(s); the selected one is used as-is (Horizon makes its own virtual environment in the install folder)"), pythons.Count)
                : L.T("沒有找到 3.10 以上、帶 tkinter 的 64 位 Python，將下載官方版本安裝到 runtime\\python", "No 64-bit Python 3.10+ with tkinter found; the official one will be installed to runtime\\python");
            nodeStatus.Text = nodes.Count > 0
                ? string.Format(L.T("已找到 Node.js {0}：{1}（將直接使用）", "Found Node.js {0}: {1} (used as-is)"), nodes[0].Ver, nodes[0].Path)
                : L.T("沒有找到 Node.js 18+，勾選後將下載官方 LTS 版本到 runtime\\node", "No Node.js 18+ found; if checked, the official LTS goes to runtime\\node");
            if (page == 1) next.Enabled = true;
        });
    }

    void ShowPage(int i)
    {
        page = i;
        for (int k = 0; k < pages.Length; k++) pages[k].Visible = k == i;
        back.Enabled = i == 1;
        next.Text = i == 1 ? L.T("安裝", "Install") : i == 3 ? L.T("完成", "Finish") : L.T("下一步 >", "Next >");
        next.Enabled = !(i == 1 && detecting) && i != 2;
        cancel.Enabled = i != 2 && i != 3;
    }

    void Next()
    {
        if (page == 0) { ShowPage(1); return; }
        if (page == 3)
        {
            if (cLaunch.Checked)
                try { Process.Start(new ProcessStartInfo(Path.Combine(dir.Text, "Horizon.exe")) { WorkingDirectory = dir.Text }); } catch { }
            Close();
            return;
        }
        if (page != 1) return;
        Area r = region.SelectedItem as Area;
        string code = r == null ? "" : r.Code == "OTHER" ? regionOther.Text.Trim().ToUpperInvariant() : r.Code;
        if (!Regex.IsMatch(code, "^[A-Z]{2}$")) { MessageBox.Show(this, L.T("請選擇所在地區，或填兩位地區代碼。", "Choose your region, or enter a 2-letter code."), Text); return; }
        string target;
        try { target = Path.GetFullPath(dir.Text.Trim()); } catch { MessageBox.Show(this, L.T("安裝位置無效。", "Invalid install location."), Text); return; }
        try
        {
            Directory.CreateDirectory(target);
            string probe = Path.Combine(target, ".write-test");
            File.WriteAllText(probe, "");
            File.Delete(probe);
        }
        catch
        {
            MessageBox.Show(this, L.T("沒有權限寫入這個資料夾。請選擇自己的使用者資料夾裏的位置（預設位置不需要管理員權限）。", "No permission to write to this folder. Choose a location in your user folder (the default needs no admin rights)."), Text);
            return;
        }
        Options o = new Options();
        o.Dir = target;
        o.Area = code;
        o.Src = (Source)source.SelectedItem;
        o.Python = pyCombo.SelectedItem as Found;
        o.Node = cNode.Checked;
        o.NodeFound = nodes.Count > 0 ? nodes[0] : null;
        o.Llama = cLlama.Checked;
        o.Docs = cDocs.Checked;
        o.Cloud = cCloud.Checked;
        o.Desktop = cDesk.Checked;
        o.Sensors = cSensors.Checked;
        ShowPage(2);
        installing = true;
        Thread t = new Thread(delegate()
        {
            string err = null;
            try { new Installer(o, Log, Prog).Run(); }
            catch (Exception e) { err = e.Message; }
            BeginInvoke((MethodInvoker)delegate
            {
                installing = false;
                if (err == null) { done = true; ShowPage(3); return; }
                Log("");
                Log("✖ " + err);
                stepLabel.Text = L.T("安裝失敗：", "Installation failed: ") + err;
                try { File.WriteAllText(Path.Combine(o.Dir, "install.log"), logBox.Text, Encoding.UTF8); } catch { }
                back.Enabled = true;
                cancel.Enabled = true;
                MessageBox.Show(this, err + "\r\n\r\n" + L.T("詳細記錄已存到安裝目錄的 install.log。可以按「上一步」修改選項後重試。", "The full log was saved to install.log in the install folder. Press Back to change options and retry."), Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
            });
        });
        t.IsBackground = true;
        t.Start();
    }

    void Log(string s)
    {
        if (InvokeRequired) { BeginInvoke((MethodInvoker)delegate { Log(s); }); return; }
        logBox.AppendText(s + "\r\n");
    }

    void Prog(int pct, string msg)
    {
        if (InvokeRequired) { BeginInvoke((MethodInvoker)delegate { Prog(pct, msg); }); return; }
        if (pct < 0) { bar.Style = ProgressBarStyle.Marquee; stepLabel.Text = msg; return; }
        bar.Style = ProgressBarStyle.Continuous;
        bar.Value = Math.Max(0, Math.Min(100, pct));
        if (!string.IsNullOrEmpty(msg)) stepLabel.Text = msg;
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (installing)
        {
            e.Cancel = true;
            MessageBox.Show(this, L.T("正在安裝，請等它完成。", "Installation in progress, please wait."), Text);
            return;
        }
        if (!done && page == 1 && MessageBox.Show(this, L.T("確定要取消安裝嗎？", "Cancel the installation?"), Text, MessageBoxButtons.YesNo) == DialogResult.No)
            e.Cancel = true;
        base.OnFormClosing(e);
    }
}

// ------------------------------------------------------------------ 解除安裝
static class Uninstaller
{
    public static int Run()
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string title = L.T("解除安裝 Horizon Agents", "Uninstall Horizon Agents");
        if (!File.Exists(Path.Combine(dir, "Horizon.exe")) && !Directory.Exists(Path.Combine(dir, "harness")))
        {
            MessageBox.Show(L.T("這裏看起來不是 Horizon Agents 的安裝目錄：", "This does not look like a Horizon Agents install folder: ") + dir, title);
            return 1;
        }
        if (MessageBox.Show(L.T("確定要從這台電腦移除 Horizon Agents 嗎？\r\n", "Remove Horizon Agents from this PC?\r\n") + dir, title, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
            return 1;
        bool wipeData = MessageBox.Show(L.T(
            "要同時刪除你的資料嗎？\r\n\r\ndata 資料夾裏有：對話記錄、記憶、加密保存的金鑰、日誌。\r\n選「否」會保留它們，重新安裝到同一位置後可以繼續用。",
            "Also delete your data?\r\n\r\nThe data folder holds your chats, memories, encrypted keys and logs.\r\nChoose No to keep them; reinstalling to the same folder picks them up again."),
            title, MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) == DialogResult.Yes;

        try
        {
            using (WebClient wc = new WebClient())
            {
                wc.Proxy = null;
                wc.Headers[HttpRequestHeader.ContentType] = "application/json";
                wc.UploadString("http://127.0.0.1:8765/api/shutdown", "{\"stop_model\": true}");
            }
            Thread.Sleep(1500);
        }
        catch { }
        foreach (string name in new string[] { "Horizon", "llama-server", "node", "python", "pythonw" })
            foreach (Process p in Process.GetProcessesByName(name))
                try { if (p.MainModule.FileName.StartsWith(dir + "\\", StringComparison.OrdinalIgnoreCase)) { p.Kill(); p.WaitForExit(5000); } } catch { }

        // 安裝程式下載的 Python 是用官方安裝檔裝的：用同一個安裝檔正式移除，「應用程式與功能」裏不會留下殘項
        string rt = Path.Combine(dir, "runtime");
        if (Directory.Exists(rt))
            foreach (string inst in Directory.GetFiles(rt, "python-*-installer.exe"))
                try { Process.Start(inst, "/quiet /uninstall").WaitForExit(300000); } catch { }

        foreach (string lnk in new string[] {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Horizon Agents.lnk"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Horizon Agents.lnk") })
            try { File.Delete(lnk); } catch { }
        try { Registry.CurrentUser.DeleteSubKeyTree(Program.UninstallKey, false); } catch { }

        string self = Assembly.GetExecutingAssembly().Location;
        foreach (string d in Directory.GetDirectories(dir))
        {
            if (!wipeData && Path.GetFileName(d).Equals("data", StringComparison.OrdinalIgnoreCase)) continue;
            try { Directory.Delete(d, true); } catch { }
        }
        foreach (string f in Directory.GetFiles(dir))
        {
            if (f.Equals(self, StringComparison.OrdinalIgnoreCase)) continue;
            if (!wipeData && Path.GetFileName(f).Equals("config.json", StringComparison.OrdinalIgnoreCase)) continue;
            try { File.Delete(f); } catch { }
        }
        // 自己正在運行，刪不掉：交給一個等兩秒再刪的 cmd
        ProcessStartInfo psi = new ProcessStartInfo("cmd.exe",
            "/c ping -n 3 127.0.0.1 >nul & del /f /q \"" + self + "\" & rmdir " + (wipeData ? "/s /q " : "") + "\"" + dir + "\"");
        psi.CreateNoWindow = true;
        psi.UseShellExecute = false;
        Process.Start(psi);
        MessageBox.Show(wipeData ? L.T("已移除 Horizon Agents。", "Horizon Agents was removed.")
                                 : L.T("已移除 Horizon Agents。你的資料保留在：\r\n", "Horizon Agents was removed. Your data is kept in:\r\n") + Path.Combine(dir, "data"), title);
        return 0;
    }
}
