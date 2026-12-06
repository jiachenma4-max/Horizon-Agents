// Horizon 溫度感測器：只有這個小程式以管理員權限運行（啟動時彈一次 UAC），
// 用 LibreHardwareMonitorLib 讀 CPU / GPU / 記憶體 / SSD 溫度，每 2 秒寫到 data\thermal-lhm.json。
// Edge、Python harness、llama-server 都保持普通權限。啟動器退出後自動結束。
// 用法：HorizonSensors.exe <LibreHardwareMonitor 目錄> <輸出 json> <啟動器 PID>
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;

static class Sensors
{
    static string lhmDir;

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length < 3) return 2;
        lhmDir = args[0];
        AppDomain.CurrentDomain.AssemblyResolve += delegate (object s, ResolveEventArgs e)
        {
            string p = Path.Combine(lhmDir, new AssemblyName(e.Name).Name + ".dll");
            return File.Exists(p) ? Assembly.LoadFrom(p) : null;
        };
        try { Run(args[1], int.Parse(args[2])); }
        catch (Exception ex) { File.WriteAllText(args[1] + ".error.txt", ex.ToString()); return 1; }
        return 0;
    }

    static string J(string s) { return "\"" + (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"") + "\""; }
    static string N(float? v) { return v.HasValue ? v.Value.ToString("0.0", CultureInfo.InvariantCulture) : "null"; }

    static void Run(string outPath, int parentPid)
    {
        LibreHardwareMonitor.Hardware.Computer c = new LibreHardwareMonitor.Hardware.Computer();
        c.IsCpuEnabled = true;
        c.IsGpuEnabled = true;
        c.IsMemoryEnabled = true;
        c.IsStorageEnabled = true;
        c.Open();
        while (true)
        {
            try { Process.GetProcessById(parentPid); }
            catch (ArgumentException) { break; } // 啟動器已退出
            float? cpu = null, gpu = null, ram = null, ssd = null;
            List<string> items = new List<string>();
            foreach (LibreHardwareMonitor.Hardware.IHardware hw in c.Hardware)
            {
                List<LibreHardwareMonitor.Hardware.IHardware> all = new List<LibreHardwareMonitor.Hardware.IHardware>();
                all.Add(hw);
                all.AddRange(hw.SubHardware);
                foreach (LibreHardwareMonitor.Hardware.IHardware h in all)
                {
                    h.Update();
                    foreach (LibreHardwareMonitor.Hardware.ISensor s in h.Sensors)
                    {
                        if (s.SensorType != LibreHardwareMonitor.Hardware.SensorType.Temperature || !s.Value.HasValue) continue;
                        float v = s.Value.Value;
                        if (v <= 0 || v > 150) continue;
                        // 「Warning / Critical Temperature」、「Distance to TjMax」等是門檻或差值，不是實際讀數
                        string sn = (s.Name ?? "").ToLowerInvariant();
                        if (sn.Contains("warning") || sn.Contains("critical") || sn.Contains("limit") ||
                            sn.Contains("threshold") || sn.Contains("distance") || sn.Contains("tjmax")) continue;
                        string type = hw.HardwareType.ToString();
                        string name = s.Name ?? "";
                        items.Add("{\"hw\":" + J(type) + ",\"device\":" + J(h.Name) + ",\"name\":" + J(name) + ",\"value\":" + N(v) + "}");
                        if (type == "Cpu" && (name.Contains("Package") || name.Contains("Core Max") || name.Contains("Tctl")))
                            cpu = Math.Max(cpu ?? 0, v);
                        else if (type.StartsWith("Gpu") && (name.Contains("Core") || name.Contains("Hot Spot")))
                            gpu = Math.Max(gpu ?? 0, v);
                        else if (type == "Memory")
                            ram = Math.Max(ram ?? 0, v);
                        else if (type == "Storage")
                            ssd = Math.Max(ssd ?? 0, v);
                    }
                }
            }
            string json = "{\"ts\":" + DateTimeOffset.UtcNow.ToUnixTimeSeconds() + ",\"cpu\":" + N(cpu) + ",\"gpu\":" + N(gpu) +
                          ",\"ram\":" + N(ram) + ",\"ssd\":" + N(ssd) + ",\"sensors\":[" + string.Join(",", items.ToArray()) + "]}";
            string tmp = outPath + ".tmp";
            File.WriteAllText(tmp, json, new UTF8Encoding(false));
            if (File.Exists(outPath)) File.Delete(outPath);
            File.Move(tmp, outPath);
            Thread.Sleep(2000);
        }
        c.Close();
        try { File.Delete(outPath); } catch { }
    }
}
