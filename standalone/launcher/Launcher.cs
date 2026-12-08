// AleAI 启动器：拉起自带的 Python，跑 app\main.py。
// 单独编译成 AleAI.exe，用户双击的就是它；pythonw 不带控制台窗口。
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{

    // 卸载前把本目录下还活着的进程结束掉（只结束从本安装目录启动的）。
    private static void KillBundled(string dir, string name)
    {
        try
        {
            foreach (var process in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(name)))
            {
                try
                {
                    var path = process.MainModule != null ? process.MainModule.FileName : "";
                    if (!string.IsNullOrEmpty(path) && path.StartsWith(dir, StringComparison.OrdinalIgnoreCase))
                    {
                        process.Kill();
                        process.WaitForExit(3000);
                    }
                }
                catch { }
            }
        }
        catch { }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        if (args.Length > 0 && args[0] == "--uninstall-kill")
        {
            KillBundled(dir, "pythonw.exe");
            KillBundled(dir, "python.exe");
            KillBundled(dir, "AleAIDoc.exe");
            KillBundled(dir, "msedgewebview2.exe");
            return 0;
        }
        string python = Path.Combine(dir, "runtime", "pythonw.exe");
        string script = Path.Combine(dir, "app", "main.py");
        if (!File.Exists(python) || !File.Exists(script))
        {
            MessageBox.Show(
                "安装不完整：找不到 runtime\\pythonw.exe 或 app\\main.py。\n请重新安装 Ale AI 助手。",
                "Ale AI 助手", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 2;
        }
        string viewer = Path.Combine(dir, "viewer", "AleAIDoc.exe");
        var start = new ProcessStartInfo();
        start.FileName = python;
        start.Arguments = "\"" + script + "\" " + string.Join(" ", args);
        start.WorkingDirectory = dir;
        start.UseShellExecute = false;
        start.EnvironmentVariables["ALEAI_VIEWER_EXE"] = viewer;
        start.EnvironmentVariables["ALEAI_HOME"] = dir;
        try
        {
            Process.Start(start);
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show("启动失败：" + ex.Message, "Ale AI 助手",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
