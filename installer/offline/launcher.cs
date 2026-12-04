using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

// Ale AI 助手：离线安装启动器。
// 只做一件事：以隐藏窗口的方式启动 PowerShell，运行同目录的 install.ps1，
// 并把 payload 目录作为 -OfflineDir 传过去。真正的界面是 install.ps1 里的 WPF 向导，
// 所以这里必须是 winexe（没有黑框），也不能用 cmd。
internal static class Launcher
{
    [STAThread]
    private static int Main()
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(dir, "install.ps1");
        string payload = Path.Combine(dir, "payload");

        if (!File.Exists(script) || !Directory.Exists(Path.Combine(payload, "stt")))
        {
            MessageBox.Show(
                "安装包不完整：没有找到 install.ps1，或 payload\\stt 目录缺失。\r\n\r\n" +
                "请把整个压缩包完整解压到一个文件夹，再运行本程序。",
                "Ale AI 助手 离线安装",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error);
            return 2;
        }

        string powershell = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.System),
            @"WindowsPowerShell\v1.0\powershell.exe");
        if (!File.Exists(powershell))
        {
            MessageBox.Show(
                "找不到 Windows PowerShell：\r\n" + powershell,
                "Ale AI 助手 离线安装",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error);
            return 3;
        }

        var start = new ProcessStartInfo
        {
            FileName = powershell,
            Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + script +
                        "\" -OfflineDir \"" + payload + "\"",
            UseShellExecute = false,
            CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden,
            WorkingDirectory = dir
        };

        try
        {
            using (Process process = Process.Start(start))
            {
                process.WaitForExit();
                return process.ExitCode;
            }
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "无法启动安装向导：\r\n" + ex.Message,
                "Ale AI 助手 离线安装",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error);
            return 4;
        }
    }
}
