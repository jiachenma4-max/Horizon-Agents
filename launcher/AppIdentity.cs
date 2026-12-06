// 讓 Edge 應用視窗在工作列上顯示 Horizon 自己的高解析度圖示：
// 1. 捷徑（桌面、開始選單）和視窗都標上同一個 AppUserModelID，工作列就按這個 ID 歸組、用捷徑的圖示；
// 2. 直接給視窗設定 ICO 裏的大 / 小圖示（WM_SETICON），不用 Edge 從 favicon 縮放出來的模糊圖示。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Management;
using System.Runtime.InteropServices;
using System.Text;

static class AppIdentity
{
    public const string AppId = "HorizonAgents.Desktop";

    [DllImport("shell32.dll")] static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string id);
    [DllImport("shell32.dll")] static extern int SHGetPropertyStoreForWindow(IntPtr hwnd, ref Guid iid, [MarshalAs(UnmanagedType.Interface)] out IPropertyStore store);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr hWnd, StringBuilder sb, int max);
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr hWnd, uint msg, IntPtr wp, IntPtr lp);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int i);
    [DllImport("ole32.dll")] static extern int PropVariantClear(ref PropVariant pv);
    delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore
    {
        void GetCount(out uint c);
        void GetAt(uint i, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropVariant pv);
        void SetValue(ref PropertyKey key, ref PropVariant pv);
        void Commit();
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey { public Guid fmtid; public uint pid; public PropertyKey(Guid g, uint p) { fmtid = g; pid = p; } }

    [StructLayout(LayoutKind.Explicit, Size = 16)]
    struct PropVariant { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr p; }

    static readonly Guid AumidFmt = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");
    static PropertyKey KeyId = new PropertyKey(AumidFmt, 5);
    static PropertyKey KeyRelaunchCmd = new PropertyKey(AumidFmt, 2);
    static PropertyKey KeyRelaunchIcon = new PropertyKey(AumidFmt, 3);
    static PropertyKey KeyRelaunchName = new PropertyKey(AumidFmt, 4);

    static void SetString(IPropertyStore store, PropertyKey key, string value)
    {
        PropVariant pv = new PropVariant();
        pv.vt = 31; // VT_LPWSTR
        pv.p = Marshal.StringToCoTaskMemUni(value);
        try { store.SetValue(ref key, ref pv); }
        finally { PropVariantClear(ref pv); }
    }

    public static void SetProcessId() { try { SetCurrentProcessExplicitAppUserModelID(AppId); } catch { } }

    // ---------------- 捷徑 ----------------
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")] class ShellLink { }

    [ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder f, int cch, IntPtr fd, uint flags);
        void GetIDList(out IntPtr ppidl);
        void SetIDList(IntPtr pidl);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int cch);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int cch);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int cch);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetHotkey(out short k);
        void SetHotkey(short k);
        void GetShowCmd(out int c);
        void SetShowCmd(int c);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int cch, out int i);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string s, int i);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string s, uint r);
        void Resolve(IntPtr hwnd, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string s);
    }

    [ComImport, Guid("0000010b-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPersistFile
    {
        void GetClassID(out Guid c);
        [PreserveSig] int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string f, uint mode);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string f, bool remember);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string f);
        void GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string f);
    }

    public static void WriteShortcut(string lnkPath, string exe, string workDir)
    {
        IShellLinkW link = (IShellLinkW)new ShellLink();
        link.SetPath(exe);
        link.SetWorkingDirectory(workDir);
        link.SetIconLocation(exe, 0);
        link.SetDescription("Horizon Agents — 本地 Qwen4 智能體");
        IPropertyStore store = (IPropertyStore)link;
        SetString(store, KeyId, AppId);
        store.Commit();
        ((IPersistFile)link).Save(lnkPath, true);
    }

    /// 桌面已有捷徑就更新；開始選單總是建一個（工作列按 AppUserModelID 找圖示時會用到它）。
    public static void EnsureShortcuts(string exe, string root)
    {
        try
        {
            string desk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Horizon Agents.lnk");
            if (File.Exists(desk)) WriteShortcut(desk, exe, root);
            string start = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Horizon Agents.lnk");
            WriteShortcut(start, exe, root);
        }
        catch { }
    }

    // ---------------- Edge 應用視窗 ----------------
    static Icon bigIcon, smallIcon;

    static HashSet<uint> ProfilePids(string profileDir)
    {
        HashSet<uint> pids = new HashSet<uint>();
        try
        {
            using (ManagementObjectSearcher s = new ManagementObjectSearcher("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='msedge.exe'"))
                foreach (ManagementObject o in s.Get())
                {
                    string cmd = (o["CommandLine"] as string) ?? "";
                    if (cmd.IndexOf(profileDir, StringComparison.OrdinalIgnoreCase) >= 0) pids.Add((uint)o["ProcessId"]);
                }
        }
        catch { }
        return pids;
    }

    /// 找到 Horizon 自己那個 Edge 設定檔開出的頂層視窗，給它標 ID、換圖示。返回處理了幾個視窗。
    public static int BrandWindows(string profileDir, string exe, string icoPath)
    {
        if (bigIcon == null)
        {
            bigIcon = new Icon(icoPath, new Size(GetSystemMetrics(11) * 2, GetSystemMetrics(12) * 2)); // SM_CXICON 的兩倍，交給系統往下縮更清晰
            smallIcon = new Icon(icoPath, new Size(GetSystemMetrics(49), GetSystemMetrics(50)));       // SM_CXSMICON
        }
        HashSet<uint> pids = ProfilePids(profileDir);
        if (pids.Count == 0) return 0;
        int n = 0;
        EnumWindows(delegate (IntPtr h, IntPtr l)
        {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            if (!pids.Contains(pid) || !IsWindowVisible(h)) return true;
            StringBuilder cls = new StringBuilder(64);
            GetClassName(h, cls, 64);
            if (!cls.ToString().StartsWith("Chrome_WidgetWin")) return true;
            StringBuilder title = new StringBuilder(256);
            GetWindowText(h, title, 256);
            if (title.Length == 0) return true;
            try
            {
                Guid iid = typeof(IPropertyStore).GUID;
                IPropertyStore store;
                if (SHGetPropertyStoreForWindow(h, ref iid, out store) == 0)
                {
                    SetString(store, KeyId, AppId);
                    SetString(store, KeyRelaunchCmd, "\"" + exe + "\"");
                    SetString(store, KeyRelaunchIcon, exe + ",0");
                    SetString(store, KeyRelaunchName, "Horizon Agents");
                    store.Commit();
                    Marshal.ReleaseComObject(store);
                }
            }
            catch { }
            const uint WM_SETICON = 0x80, WM_GETICON = 0x7F;
            if (SendMessage(h, WM_GETICON, (IntPtr)1, IntPtr.Zero) != bigIcon.Handle)
            {
                SendMessage(h, WM_SETICON, (IntPtr)1, bigIcon.Handle);   // ICON_BIG：工作列、Alt+Tab
                SendMessage(h, WM_SETICON, (IntPtr)0, smallIcon.Handle); // ICON_SMALL：標題列
            }
            n++;
            return true;
        }, IntPtr.Zero);
        return n;
    }
}
