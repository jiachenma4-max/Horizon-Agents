// Horizon Agents 啟動器：後台啟動 harness + 模型，用 Edge 應用模式打開介面，系統匣常駐。
// 編譯：launcher\build.cmd（用 Windows 自帶的 .NET Framework csc.exe，不需要安裝任何東西）
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("Horizon Agents")]
[assembly: System.Reflection.AssemblyProduct("Horizon Agents")]
[assembly: System.Reflection.AssemblyVersion("0.1.0.0")]

static class Program
{
    const string Url = "http://127.0.0.1:8765/";
    static string Root;
    static NotifyIcon tray;
    static Process harness;

    [STAThread]
    static void Main()
    {
        Root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        bool created;
        using (Mutex mutex = new Mutex(true, "HorizonAgentsLauncher", out created))
        {
            if (!created)
            {
                // 已經在運行：只打開視窗
                OpenWindow();
                return;
            }
            Application.EnableVisualStyles();
            AppIdentity.SetProcessId();
            AppIdentity.EnsureShortcuts(Application.ExecutablePath, Root);
            StartSensors();
            Thread brand = new Thread(BrandLoop);
            brand.IsBackground = true;
            brand.Start();
            tray = new NotifyIcon();
            tray.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            tray.Text = "Horizon Agents";
            ContextMenuStrip menu = new ContextMenuStrip();
            menu.Items.Add("打開 Horizon", null, delegate { OpenWindow(); });
            menu.Items.Add("打開日誌資料夾", null, delegate { Process.Start("explorer.exe", "\"" + Path.Combine(Root, "data\\logs") + "\""); });
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("退出（停止模型，釋放記憶體）", null, delegate { Quit(); });
            tray.ContextMenuStrip = menu;
            tray.DoubleClick += delegate { OpenWindow(); };
            tray.Visible = true;
            Thread t = new Thread(StartAndOpen);
            t.IsBackground = true;
            t.Start();
            Application.Run();
            tray.Visible = false;
        }
    }

    // 每 2 秒檢查一次 Horizon 的 Edge 視窗，給它標上 Horizon 的應用 ID 和高解析度圖示（Edge 換 favicon 時會覆蓋，所以要持續檢查）
    static void BrandLoop()
    {
        string profile = Path.Combine(Root, "data", "edge-profile");
        string ico = Path.Combine(Root, "launcher", "horizon.ico");
        while (true)
        {
            try { AppIdentity.BrandWindows(profile, Application.ExecutablePath, ico); } catch { }
            Thread.Sleep(2000);
        }
    }

    // 以管理員權限啟動溫度感測器（會彈 UAC）。拒絕也沒關係：只是 CPU / 記憶體 / SSD 溫度讀不到。
    static void StartSensors()
    {
        try
        {
            // 上一個啟動器剛退出時，它的感測器最多 2 秒後才結束（結束時還會刪掉溫度檔）。
            // 先等它退出再判斷，否則快速重開會誤以為感測器還在跑而跳過，溫度就一直顯示不出來。
            for (int i = 0; i < 30 && Process.GetProcessesByName("HorizonSensors").Length > 0; i++) Thread.Sleep(200);
            if (Process.GetProcessesByName("HorizonSensors").Length > 0) return;
            string exe = Path.Combine(Root, "launcher", "HorizonSensors.exe");
            string lhm = FindLhm();
            if (!File.Exists(exe) || lhm == null) return;
            string outFile = Path.Combine(Root, "data", "thermal-lhm.json");
            ProcessStartInfo psi = new ProcessStartInfo(exe,
                "\"" + lhm + "\" \"" + outFile + "\" " + Process.GetCurrentProcess().Id);
            psi.UseShellExecute = true;
            psi.Verb = "runas";
            psi.WindowStyle = ProcessWindowStyle.Hidden;
            Process.Start(psi);
        }
        catch { } // 使用者在 UAC 裏選了「否」
    }

    // LibreHardwareMonitorLib 所在目錄：launcher\lhm.txt 指定的，或 runtime\ 和安裝目錄旁邊的 LibreHardwareMonitor*
    static string FindLhm()
    {
        string custom = Path.Combine(Root, "launcher", "lhm.txt");
        if (File.Exists(custom))
        {
            string c = File.ReadAllText(custom, Encoding.UTF8).Trim();
            if (File.Exists(Path.Combine(c, "LibreHardwareMonitorLib.dll"))) return c;
        }
        string[] bases = { Path.Combine(Root, "runtime"), Path.GetDirectoryName(Root) };
        foreach (string b in bases)
        {
            if (b == null || !Directory.Exists(b)) continue;
            string[] dirs = Directory.GetDirectories(b, "LibreHardwareMonitor*");
            Array.Sort(dirs);
            Array.Reverse(dirs);
            foreach (string d in dirs)
                if (File.Exists(Path.Combine(d, "LibreHardwareMonitorLib.dll"))) return d;
        }
        return null;
    }

    static bool Alive()
    {
        try
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(Url + "api/status");
            req.Timeout = 2000;
            req.Proxy = null;
            using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                return resp.StatusCode == HttpStatusCode.OK;
        }
        catch { return false; }
    }

    static string FindPythonw()
    {
        string custom = Path.Combine(Root, "launcher\\python.txt");
        if (File.Exists(custom))
        {
            string p = File.ReadAllText(custom, Encoding.UTF8).Trim();
            if (File.Exists(p)) return p;
        }
        // 安裝程式建立的虛擬環境優先，其次是安裝程式下載的 Python
        string[] known = {
            Path.Combine(Root, ".venv\\Scripts\\pythonw.exe"),
            Path.Combine(Root, "runtime\\python\\pythonw.exe"),
        };
        foreach (string k in known) if (File.Exists(k)) return k;
        foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
        {
            try
            {
                string c = Path.Combine(dir.Trim(), "pythonw.exe");
                if (File.Exists(c) && !c.Contains("WindowsApps")) return c;
            }
            catch { }
        }
        return null;
    }

    static void StartAndOpen()
    {
        if (!Alive())
        {
            string py = FindPythonw();
            if (py == null)
            {
                MessageBox.Show("找不到 pythonw.exe。\n請重新執行安裝程式，或在 launcher\\python.txt 裏寫上 pythonw.exe 的完整路徑。", "Horizon Agents");
                Quit();
                return;
            }
            ProcessStartInfo psi = new ProcessStartInfo(py, "-m harness --start-model --no-browser --log");
            psi.WorkingDirectory = Root;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            harness = Process.Start(psi);
            tray.ShowBalloonTip(4000, "Horizon Agents", "正在啟動，模型載入約需 10–20 秒…", ToolTipIcon.Info);
            for (int i = 0; i < 120 && !Alive(); i++)
            {
                Thread.Sleep(500);
                if (harness.HasExited) break;
            }
            if (!Alive())
            {
                MessageBox.Show("Harness 啟動失敗，請查看 data\\logs\\harness.log", "Horizon Agents");
                Quit();
                return;
            }
        }
        OpenWindow();
    }

    static void OpenWindow()
    {
        string[] edges = {
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86) + "\\Microsoft\\Edge\\Application\\msedge.exe",
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles) + "\\Microsoft\\Edge\\Application\\msedge.exe",
        };
        string root = Root ?? AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        foreach (string e in edges)
        {
            if (!File.Exists(e)) continue;
            // 獨立的瀏覽器資料夾：像單獨的桌面程式，不和你平時的 Edge 混在一起
            string profile = Path.Combine(root, "data\\edge-profile");
            Process.Start(e, "--app=" + Url + " --user-data-dir=\"" + profile + "\" --window-size=1440,920 --no-first-run --no-default-browser-check");
            return;
        }
        Process.Start(Url);
    }

    static void Quit()
    {
        try
        {
            using (WebClient wc = new WebClient())
            {
                wc.Proxy = null;
                wc.Headers[HttpRequestHeader.ContentType] = "application/json";
                wc.UploadString(Url + "api/shutdown", "{\"stop_model\": true}");
            }
        }
        catch { }
        try
        {
            if (harness != null && !harness.HasExited && !harness.WaitForExit(4000)) harness.Kill();
        }
        catch { }
        if (tray != null) tray.Visible = false;
        Application.Exit();
    }
}
