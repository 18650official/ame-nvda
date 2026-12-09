// AleAIDoc —— AleAI 的本地文档渲染窗口。
//
// 一个进程同时做三件事：
//   1. 开一个深色高对比度的 WebView2 窗口，把本地 HTML 渲染成可读文档；
//   2. 在 127.0.0.1 上开一个只服务本机的 HTTP 接口，给助手（NVDA 插件）读写；
//   3. 盯着当前文件，改动就把版本号加一，页面自己会重新拉取。
//
// 关键约束：窗口属于这个进程，不属于 NVDA。助手退出、NVDA 重启都不影响它继续渲染。

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace AleAIDoc
{
    internal static class Program
    {
        private const string AppVersion = "0.1.0";
        private const int MaxHistory = 10;
        private const long MaxDocBytes = 4L * 1024 * 1024;

        private static string _exeDir;
        private static string _webDir;
        private static string _dataDir;
        private static string _logPath;
        private static string _statePath;
        private static readonly object LogLock = new object();
        private static readonly object StateLock = new object();

        private static string _file = "";
        private static long _rev = 1;
        private static long _lastTicks = -1;
        private static long _lastLength = -1;
        private static string _lastChange = "";
        private static readonly List<string> History = new List<string>();
        private static Form _form;
        private static WebView2 _view;
        private static bool _webReady;
        private static int _port;
        private static IntPtr _hwnd = IntPtr.Zero;
        private static System.Threading.Timer _watch;
        private static bool _apiOnly;
        private static bool _closing;
        private static int _zoom = 100;
        private static string _uiPath;

        // ---- PDF 双视口 ----
        // 左窗格是一页原样图片（pdfium 渲的 PNG），右窗格是这一页的 Markdown。
        // PDF 的解析、OCR 全在 stt/pdfworker.py 这个子进程里做，本进程只负责
        // 起停它、把事件拼成 Markdown、把图片路径交给页面。
        private static string _pdfSource = "";
        private static string _pdfName = "";
        private static string _pdfWork = "";
        private static string _pdfPython = "";
        private static string _pdfWorkerScript = "";
        private static string _cliPython = "";
        private static string _cliWorker = "";
        private static string _cliWork = "";
        private static Process _pdfWorker;
        private static StreamWriter _pdfIn;
        private static readonly object WorkerLock = new object();
        private static readonly object PdfLock = new object();
        private static readonly Dictionary<int, string> PdfPages = new Dictionary<int, string>();
        private static readonly Dictionary<int, string> PdfImages = new Dictionary<int, string>();
        private static readonly HashSet<int> PdfPending = new HashSet<int>();
        private static readonly List<Dictionary<string, object>> PdfToc = new List<Dictionary<string, object>>();
        private static int _pdfPage = 1;
        private static int _pdfTotal = 0;
        // 画布覆盖的连续页范围（1 起，0 表示还没开始）
        private static int _pdfStart = 0;
        private static int _pdfEnd = 0;
        private static int _pdfWidth = 1400;
        private static int _panePercent = 42;
        // 原页是否反色显示（Zotero 主题那套）。插图要跟着走：白底图在深色里刺眼。
        private static bool _pdfInvert = true;
        private static long _pdfBatch;
        private static string _pdfStatus = "";
        private static string _pdfError = "";
        private static System.Threading.Tasks.TaskCompletionSource<string> _outlineWait;
        private static string _outlineWaitEvent = "outline";
        private static string _pdfOutline = "";

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);

        [DllImport("user32.dll")]
        private static extern int GetDpiForWindow(IntPtr hwnd);

        // ---------------------------------------------------------------- 入口

        [STAThread]
        private static void Main(string[] args)
        {
            _exeDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            _webDir = Path.Combine(_exeDir, "web");

            string file = null;
            string dataDir = null;
            _port = 0;
            _apiOnly = false;
            string logArg = null;
            string titleExtra = null;

            for (int i = 0; i < args.Length; i++)
            {
                switch (args[i])
                {
                    case "--path": file = args[++i]; break;
                    case "--port": _port = int.Parse(args[++i]); break;
                    case "--data-dir": dataDir = args[++i]; break;
                    case "--log": logArg = args[++i]; break;
                    case "--title": titleExtra = args[++i]; break;
                    case "--api-only": _apiOnly = true; break;
                    case "--pdf": _pdfSource = args[++i]; break;
                    case "--work": _pdfWork = args[++i]; _cliWork = _pdfWork; break;
                    case "--python": _pdfPython = args[++i]; _cliPython = _pdfPython; break;
                    case "--worker": _pdfWorkerScript = args[++i]; _cliWorker = _pdfWorkerScript; break;
                    case "--pdf-width": _pdfWidth = int.Parse(args[++i]); break;
                }
            }

            _dataDir = string.IsNullOrEmpty(dataDir) ? DefaultDataDir() : dataDir;
            try { Directory.CreateDirectory(_dataDir); } catch { }
            _logPath = string.IsNullOrEmpty(logArg) ? Path.Combine(_dataDir, "viewer.log") : logArg;
            _statePath = Path.Combine(_dataDir, "viewer.json");

            Log("start pid=" + System.Diagnostics.Process.GetCurrentProcess().Id + " args=" + string.Join(" ", args));
            LoadHistory();
            LoadZoom();

            // 已经有一个活着的窗口：把文件交给它，自己退出。
            if (!_apiOnly)
            {
                string running = RunningPort();
                if (running != null && !string.IsNullOrEmpty(_pdfSource))
                {
                    // PDF 要连“工人怎么起”一起交过去，不能走 /api/open（那是换 Markdown 文件）。
                    try
                    {
                        string body = "{\"source\":" + Js(_pdfSource) + ",\"work\":" + Js(_pdfWork) +
                                      ",\"python\":" + Js(_pdfPython) + ",\"worker\":" + Js(_pdfWorkerScript) + "}";
                        string reply = PostJson("http://127.0.0.1:" + running + "/api/pdfopen", body, 8000);
                        Log("pdf handed off to running instance: " + running + " -> " + reply);
                        if (reply.Contains("\"ok\":true")) return;
                    }
                    catch (Exception ex)
                    {
                        Log("pdf handoff failed, starting new window: " + ex.Message);
                    }
                }
                else if (running != null && !string.IsNullOrEmpty(file))
                {
                    try
                    {
                        string reply = PostJson("http://127.0.0.1:" + running + "/api/open",
                            "{\"path\":" + Js(file) + "}", 4000);
                        Log("handed off to running instance: " + running + " -> " + reply);
                        return;
                    }
                    catch (Exception ex)
                    {
                        Log("handoff failed, starting new window: " + ex.Message);
                    }
                }
            }

            if (!string.IsNullOrEmpty(_pdfSource))
            {
                // PDF 模式下打开的 Markdown 文件是渲染窗口自己拼出来的缓冲文件。
                PreparePdfWork();
            }

            if (!string.IsNullOrEmpty(file))
            {
                if (!File.Exists(file))
                {
                    // 不弹模态框：窗口照样开，页面里会写明“文件不在这里”。
                    // 弹框会把调用方卡住，之前就因为一个坏路径把整个工具调用挂死。
                    Log("path missing, window will show it as missing: " + file);
                }
                try
                {
                    _file = Path.GetFullPath(file);
                }
                catch (Exception ex)
                {
                    Log("path rejected: " + ex.Message);
                    _file = file;
                }
                PushHistory(_file);
                _lastTicks = -1;
                _lastLength = -1;
            }

            if (!_apiOnly && !Directory.Exists(_webDir))
            {
                Fail("缺少界面文件：" + _webDir);
                return;
            }

            Server.Start(HandleRequest, _port);
            _port = Server.Port;
            Log("listening on 127.0.0.1:" + _port);

            if (!string.IsNullOrEmpty(_pdfSource))
            {
                StartPdfWorker();
            }

            _watch = new System.Threading.Timer(WatchTick, null, 400, 400);

            if (_apiOnly)
            {
                Log("api-only mode, serving until killed");
                Thread.Sleep(Timeout.Infinite);
                return;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            _form = BuildForm(titleExtra);
            Application.Run(_form);

            _closing = true;
            try { if (_watch != null) _watch.Dispose(); } catch { }
            StopPdfWorker();
            try { Server.Stop(); } catch { }
            try { if (_hwnd != IntPtr.Zero && File.Exists(_statePath)) File.Delete(_statePath); } catch { }
            Log("exit");
        }

        private static string DefaultDataDir()
        {
            string appData = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
            return Path.Combine(appData, "nvda", "ale-ai");
        }

        // ---------------------------------------------------------------- 窗口

        private static Form BuildForm(string titleExtra)
        {
            var form = new Form
            {
                Text = WindowTitle(titleExtra),
                Width = 940,
                Height = 760,
                MinimumSize = new Size(420, 320),
                BackColor = Color.FromArgb(15, 17, 21),
                StartPosition = FormStartPosition.CenterScreen,
                KeyPreview = true,
            };

            _view = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = Color.FromArgb(15, 17, 21) };
            form.Controls.Add(_view);

            form.HandleCreated += (s, e) =>
            {
                _hwnd = form.Handle;
                ApplyDarkTitleBar(form.Handle);
                ApplyDpiSize(form);
                Log("hwnd=" + _hwnd.ToInt64() + " hex=" + _hwnd.ToString("X"));
                WriteState();
            };

            form.FormClosed += (s, e) => { Application.ExitThread(); };

            form.Shown += async (s, e) =>
            {
                try
                {
                    var options = new CoreWebView2EnvironmentOptions();
                    string userData = Path.Combine(_dataDir, "viewer-data");
                    Directory.CreateDirectory(userData);
                    var env = await CoreWebView2Environment.CreateAsync(null, userData, options);
                    await _view.EnsureCoreWebView2Async(env);

                    var settings = _view.CoreWebView2.Settings;
                    settings.AreDefaultContextMenusEnabled = false;
                    settings.AreDevToolsEnabled = false;
                    settings.IsStatusBarEnabled = false;
                    settings.AreBrowserAcceleratorKeysEnabled = false;
                    settings.IsZoomControlEnabled = true;

                    _webReady = true;
                    // 页面就是应用本身：任何跳出 127.0.0.1 的导航都不许发生，
                    // 一律交给系统默认浏览器打开。否则点一下正文里的超链接，
                    // 整个文档界面就被一个网址顶掉了，用户还退不回来。
                    _view.CoreWebView2.NavigationStarting += (s2, e2) =>
                    {
                        if (IsAppUrl(e2.Uri)) return;
                        e2.Cancel = true;
                        Log("blocked in-place navigation: " + e2.Uri);
                        OpenExternal(e2.Uri);
                    };
                    _view.CoreWebView2.NewWindowRequested += (s2, e2) =>
                    {
                        e2.Handled = true;
                        Log("new window request: " + e2.Uri);
                        OpenExternal(e2.Uri);
                    };
                    _view.CoreWebView2.NavigationCompleted += (s2, e2) =>
                    {
                        Log("navigation completed ok=" + e2.IsSuccess + " url=" + _view.CoreWebView2.Source);
                        WriteState();
                    };
                    NavigateHome();
                    Log("webview ready");
                    WriteState();
                }
                catch (Exception ex)
                {
                    Log("webview failed: " + ex);
                    MessageBox.Show(
                        "无法启动内置渲染引擎（WebView2）。\n\n" +
                        "安装包会把运行时一起装好；如果这是手动拷贝的版本，请重新运行 AleAI 安装程序。\n\n" +
                        ex.Message,
                        "AleAI 文档窗口",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error);
                    _closing = true;
                    form.Close();
                }
            };

            // F5 回到文档页面：万一界面被顶掉了，一个键就能救回来。
            form.KeyDown += (s, e) =>
            {
                if (e.KeyCode == Keys.F5)
                {
                    NavigateHome();
                    e.Handled = true;
                }
            };

            return form;
        }

        private static string WindowTitle(string extra)
        {
            if (!string.IsNullOrEmpty(_pdfSource) && !string.IsNullOrEmpty(_pdfName))
                return "AleAI 文档 — " + _pdfName;
            if (string.IsNullOrEmpty(_file))
                return "AleAI 文档窗口";
            string name = Path.GetFileName(_file);
            return "AleAI 文档 — " + name;
        }

        // PDF 模式下标题写书的文件名；Markdown 模式写文件本身。
        private static string DisplayName()
        {
            if (!string.IsNullOrEmpty(_pdfSource))
                return string.IsNullOrEmpty(_pdfName) ? Path.GetFileName(_pdfSource) : _pdfName;
            return string.IsNullOrEmpty(_file) ? "" : Path.GetFileName(_file);
        }

        // 声明了 PerMonitorV2 之后，窗口尺寸按真实像素算：125% 的屏幕上要把逻辑尺寸
        // 乘回去，否则窗口会比以前小一圈。WinForms 自己那套 Font 缩放会算反，所以关掉它。
        private static void ApplyDpiSize(Form form)
        {
            try
            {
                int dpi = GetDpiForWindow(form.Handle);
                if (dpi <= 0) dpi = 96;
                float scale = dpi / 96f;
                form.AutoScaleMode = AutoScaleMode.None;
                form.Size = new Size((int)(940 * scale), (int)(760 * scale));
                form.MinimumSize = new Size((int)(420 * scale), (int)(320 * scale));
                Log("dpi=" + dpi + " window=" + form.Width + "x" + form.Height);
            }
            catch (Exception ex) { Log("dpi size failed: " + ex.Message); }
        }

        private static void ApplyDarkTitleBar(IntPtr hwnd)
        {
            try
            {
                int on = 1;
                if (DwmSetWindowAttribute(hwnd, 20, ref on, sizeof(int)) != 0)
                    DwmSetWindowAttribute(hwnd, 19, ref on, sizeof(int));
            }
            catch { }
        }

        private static bool IsAppUrl(string uri)
        {
            if (string.IsNullOrEmpty(uri)) return true;
            if (uri.StartsWith("about:", StringComparison.OrdinalIgnoreCase) ||
                uri.StartsWith("data:", StringComparison.OrdinalIgnoreCase)) return true;
            string prefix = "http://127.0.0.1:" + _port;
            if (!uri.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) return false;
            string rest = uri.Substring(prefix.Length);
            if (rest.Length == 0 || rest == "/") return true;
            // 页面只有三个合法入口：接口、界面资源、根。其它一切（比如 Word 目录里
            // 漏出来的 /_Toc123）都不许把页面顶掉。
            return rest.StartsWith("/api/", StringComparison.OrdinalIgnoreCase)
                || rest.StartsWith("/vendor/", StringComparison.OrdinalIgnoreCase)
                || rest.StartsWith("/index.html", StringComparison.OrdinalIgnoreCase);
        }

        private static void NavigateHome()
        {
            if (!_webReady || _view == null) return;
            try
            {
                // 从 HTTP 线程调用时不能直接碰 WebView2，必须回到 UI 线程。
                if (_form != null && !_form.IsDisposed && _form.InvokeRequired)
                {
                    _form.BeginInvoke((Action)NavigateHomeCore);
                    return;
                }
                NavigateHomeCore();
            }
            catch (Exception ex) { Log("navigate home failed: " + ex.Message); }
        }

        private static void NavigateHomeCore()
        {
            try
            {
                _view.CoreWebView2.Navigate("http://127.0.0.1:" + _port + "/");
            }
            catch (Exception ex) { Log("navigate home failed: " + ex.Message); }
        }

        private static void OpenExternal(string url)
        {
            try
            {
                System.Diagnostics.Process.Start(
                    new System.Diagnostics.ProcessStartInfo(url) { UseShellExecute = true });
                Log("opened externally: " + url);
            }
            catch (Exception ex) { Log("open external failed: " + ex.Message); }
        }

        // 文档里的链接：页内锚点自己滚，外部网址交给浏览器，相对路径交给默认程序。
        private static Response OpenLink(Request req)
        {
            string url = BodyString(req, "url");
            if (string.IsNullOrEmpty(url)) return Error(400, "缺少 url");
            if (url.StartsWith("#"))
                return Json(new Dictionary<string, object> { { "ok", true }, { "anchor", url.Substring(1) } });

            string target = url;
            if (url.IndexOf("://", StringComparison.Ordinal) < 0 &&
                !url.StartsWith("mailto:", StringComparison.OrdinalIgnoreCase))
            {
                string directory;
                lock (StateLock)
                {
                    directory = string.IsNullOrEmpty(_file) ? null : Path.GetDirectoryName(_file);
                }
                if (string.IsNullOrEmpty(directory)) return Error(400, "没有打开的文档");
                try
                {
                    string root = Path.GetFullPath(directory).TrimEnd(Path.DirectorySeparatorChar)
                        + Path.DirectorySeparatorChar;
                    string full = Path.GetFullPath(
                        Path.Combine(directory, Uri.UnescapeDataString(url.Replace('/', Path.DirectorySeparatorChar))));
                    if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase))
                        return Error(403, "链接指向文档目录之外");
                    if (!File.Exists(full)) return Error(404, "链接目标不存在：" + url);
                    target = full;
                }
                catch (Exception ex)
                {
                    return Error(400, "链接无法解析：" + ex.Message);
                }
            }
            OpenExternal(target);
            return Json(new Dictionary<string, object> { { "ok", true }, { "opened", target } });
        }

        private static void Fail(string message)
        {
            Log("fatal: " + message);
            MessageBox.Show(message, "AleAI 文档窗口", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Environment.Exit(2);
        }

        // ---------------------------------------------------------------- 状态

        private static void LoadHistory()
        {
            try
            {
                string path = Path.Combine(_dataDir, "doc-history.json");
                if (!File.Exists(path)) return;
                var items = new JavaScriptSerializer().Deserialize<List<string>>(File.ReadAllText(path, Encoding.UTF8));
                if (items != null)
                {
                    foreach (string item in items)
                    {
                        if (!string.IsNullOrEmpty(item) && History.Count < MaxHistory && !History.Contains(item))
                            History.Add(item);
                    }
                }
            }
            catch (Exception ex) { Log("history load failed: " + ex.Message); }
        }

        private static void SaveHistory()
        {
            try
            {
                string path = Path.Combine(_dataDir, "doc-history.json");
                File.WriteAllText(path, new JavaScriptSerializer().Serialize(History), new UTF8Encoding(false));
            }
            catch (Exception ex) { Log("history save failed: " + ex.Message); }
        }

        // 缩放比例记在 viewer-ui.json，下次开窗还是用户习惯的大小。
        private static void LoadZoom()
        {
            _uiPath = Path.Combine(_dataDir, "viewer-ui.json");
            try
            {
                if (!File.Exists(_uiPath)) return;
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(
                    File.ReadAllText(_uiPath, Encoding.UTF8));
                object value;
                if (data != null && data.TryGetValue("zoom", out value))
                {
                    int zoom;
                    if (int.TryParse(Convert.ToString(value), out zoom))
                        _zoom = ClampZoom(zoom);
                }
                if (data != null && data.TryGetValue("pane", out value))
                {
                    int pane;
                    if (int.TryParse(Convert.ToString(value), out pane))
                        _panePercent = ClampPane(pane);
                }
                if (data != null && data.TryGetValue("invert", out value))
                {
                    bool invert;
                    if (bool.TryParse(Convert.ToString(value), out invert)) _pdfInvert = invert;
                }
            }
            catch (Exception ex) { Log("zoom load failed: " + ex.Message); }
        }

        private static void SaveZoom()
        {
            try
            {
                if (string.IsNullOrEmpty(_uiPath)) return;
                var data = new Dictionary<string, object>
                {
                    { "zoom", _zoom },
                    { "pane", _panePercent },
                    { "invert", _pdfInvert },
                };
                File.WriteAllText(_uiPath, new JavaScriptSerializer().Serialize(data), new UTF8Encoding(false));
            }
            catch (Exception ex) { Log("zoom save failed: " + ex.Message); }
        }

        private static int ClampZoom(int value)
        {
            if (value < 70) return 70;
            if (value > 200) return 200;
            return value;
        }

        // 左窗格宽度：窄了看不清原页，宽了右边没地方。20%~75% 之间。
        private static int ClampPane(int value)
        {
            if (value < 20) return 20;
            if (value > 75) return 75;
            return value;
        }

        // 分栏宽度也是套接字接口：助手说“PDF 区域宽一点”就走这里。
        private static Response SetPane(Request req)
        {
            int next = _panePercent;
            string action = BodyString(req, "action");
            string raw = BodyString(req, "value");
            string delta = BodyString(req, "delta");
            if (action == "reset") next = 38;
            else if (action == "in") next = _panePercent + 5;
            else if (action == "out") next = _panePercent - 5;
            else if (action == "wide") next = _panePercent + 8;
            else if (action == "narrow") next = _panePercent - 8;
            else if (!string.IsNullOrEmpty(raw))
            {
                int parsed;
                if (int.TryParse(raw, out parsed)) next = parsed;
            }
            else if (!string.IsNullOrEmpty(delta))
            {
                int parsed;
                if (int.TryParse(delta, out parsed)) next = _panePercent + parsed;
            }
            _panePercent = ClampPane(next);
            SaveZoom();
            Log("pane -> " + _panePercent + "%");
            return PdfState();
        }

        private static Response SetZoom(Request req)
        {
            int next = _zoom;
            string action = BodyString(req, "action");
            string raw = BodyString(req, "value");
            string delta = BodyString(req, "delta");

            if (!string.IsNullOrEmpty(action))
            {
                if (action == "reset") next = 100;
                else if (action == "in") next = _zoom + 10;
                else if (action == "out") next = _zoom - 10;
            }
            else if (!string.IsNullOrEmpty(raw))
            {
                int parsed;
                if (int.TryParse(raw, out parsed)) next = parsed;
            }
            else if (!string.IsNullOrEmpty(delta))
            {
                int parsed;
                if (int.TryParse(delta, out parsed)) next = _zoom + parsed;
            }

            _zoom = ClampZoom(next);
            SaveZoom();
            Log("zoom -> " + _zoom + "%");
            WriteState();
            return Json(new Dictionary<string, object>
            {
                { "ok", true }, { "zoom", _zoom },
            });
        }

        private static void PushHistory(string path)
        {
            History.RemoveAll(p => string.Equals(p, path, StringComparison.OrdinalIgnoreCase));
            History.Insert(0, path);
            while (History.Count > MaxHistory) History.RemoveAt(History.Count - 1);
            SaveHistory();
        }

        private static void SetFile(string path, bool remember)
        {
            lock (StateLock)
            {
                _file = Path.GetFullPath(path);
                _lastTicks = -1;
                _lastLength = -1;
                _rev++;
                _lastChange = DateTime.Now.ToString("HH:mm:ss");
                if (remember) PushHistory(_file);
            }
            Log("open " + _file);
            if (_form != null && !_form.IsDisposed)
            {
                try
                {
                    _form.BeginInvoke((Action)(() =>
                    {
                        _form.Text = WindowTitle(null);
                        WriteState();
                    }));
                }
                catch { }
            }
            else
            {
                WriteState();
            }
        }

        private static void Bump(string why)
        {
            lock (StateLock)
            {
                _rev++;
                _lastChange = DateTime.Now.ToString("HH:mm:ss");
            }
            Log("rev bump (" + why + ") -> " + _rev);
            WriteState();
        }

        // 每 400ms 看一次文件，变了就通知页面。比 FileSystemWatcher 可靠（后者在
        // 编辑器的“写临时文件再改名”模式下经常丢事件）。
        private static void WatchTick(object _)
        {
            if (_closing) return;
            string path;
            lock (StateLock) path = _file;
            if (string.IsNullOrEmpty(path)) return;
            try
            {
                var info = new FileInfo(path);
                if (!info.Exists) return;
                long ticks = info.LastWriteTimeUtc.Ticks;
                long length = info.Length;
                lock (StateLock)
                {
                    if (ticks != _lastTicks || length != _lastLength)
                    {
                        _lastTicks = ticks;
                        _lastLength = length;
                        _rev++;
                        _lastChange = DateTime.Now.ToString("HH:mm:ss");
                        Log("file changed -> rev " + _rev + " len " + length);
                        WriteState();
                    }
                }
            }
            catch { }
        }

        private static void WriteState()
        {
            try
            {
                var data = new Dictionary<string, object>
                {
                    { "ok", true },
                    { "app", "AleAIDoc" },
                    { "version", AppVersion },
                    { "pid", System.Diagnostics.Process.GetCurrentProcess().Id },
                    { "port", _port },
                    { "hwnd", _hwnd.ToInt64() },
                    { "hwnd_hex", _hwnd == IntPtr.Zero ? "" : _hwnd.ToString("X") },
                    { "file", _file },
                    { "name", string.IsNullOrEmpty(_file) ? "" : Path.GetFileName(_file) },
                    { "rev", _rev },
                    { "webview_ready", _webReady },
                    { "updated", _lastChange },
                    { "zoom", _zoom },
                    { "api_only", _apiOnly },
                    { "pdf", !string.IsNullOrEmpty(_pdfSource) },
                    { "pdf_page", _pdfPage },
                    { "pdf_total", _pdfTotal },
                    { "window_title", string.IsNullOrEmpty(_file) ? "AleAI 文档窗口" : "AleAI 文档 — " + Path.GetFileName(_file) },
                };
                string tmp = _statePath + ".tmp";
                File.WriteAllText(tmp, new JavaScriptSerializer().Serialize(data), new UTF8Encoding(false));
                if (File.Exists(_statePath)) File.Delete(_statePath);
                File.Move(tmp, _statePath);
            }
            catch (Exception ex) { Log("state write failed: " + ex.Message); }
        }

        private static string RunningPort()
        {
            try
            {
                if (!File.Exists(_statePath)) return null;
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(
                    File.ReadAllText(_statePath, Encoding.UTF8));
                if (data == null || !data.ContainsKey("port")) return null;
                string port = Convert.ToString(data["port"]);
                string pid = Convert.ToString(data["pid"]);
                int pidValue;
                if (int.TryParse(pid, out pidValue))
                {
                    try { System.Diagnostics.Process.GetProcessById(pidValue); }
                    catch { return null; }
                }
                string reply = GetText("http://127.0.0.1:" + port + "/api/ping", 1200);
                return reply.Contains("\"AleAIDoc\"") ? port : null;
            }
            catch { return null; }
        }

        // ---------------------------------------------------------------- PDF 双视口

        // PDF 的解析在 Python 工人里（pdfium + RapidOCR），本进程不管文字怎么来的。
        // 分工：
        //   工人   → 一页的原样图片 + 这一页的 Markdown；
        //   本进程 → 起一个窗口、把 1~3 页拼成右窗格、告诉页面图片在哪；
        //   助手   → 只管“翻到第几页/第几章”，不碰解析。
        // 这样缓存不会错乱：页的键是（文件摘要, 页码），工人自己按文件内容算。

        private static void PreparePdfWork()
        {
            try
            {
                if (string.IsNullOrEmpty(_pdfWork))
                    _pdfWork = Path.Combine(_dataDir, "pdf-buffer",
                        (Path.GetFileNameWithoutExtension(_pdfSource) + "-" + ShortHash(_pdfSource)));
                Directory.CreateDirectory(_pdfWork);
                foreach (string sub in new[] { "pdfpage", "images" })
                {
                    try { Directory.CreateDirectory(Path.Combine(_pdfWork, sub)); } catch { }
                }
                _file = Path.Combine(_pdfWork, "current.md");
                if (!File.Exists(_file))
                    File.WriteAllText(_file, "*正在打开 PDF…*\n", new UTF8Encoding(false));
                _pdfName = Path.GetFileName(_pdfSource);
                _lastTicks = -1;
                _lastLength = -1;
                PushHistory(_file);
                Log("pdf mode: source=" + _pdfSource + " work=" + _pdfWork);
            }
            catch (Exception ex)
            {
                Log("pdf prepare failed: " + ex.Message);
            }
        }

        private static string ShortHash(string text)
        {
            using (var sha = System.Security.Cryptography.SHA1.Create())
            {
                byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes(text ?? ""));
                var sb = new StringBuilder();
                for (int i = 0; i < 4 && i < hash.Length; i++) sb.Append(hash[i].ToString("x2"));
                return sb.ToString();
            }
        }

        private static void StartPdfWorker()
        {
            if (string.IsNullOrEmpty(_pdfWorkerScript) || string.IsNullOrEmpty(_pdfPython))
            {
                _pdfStatus = "缺少 Python 或 pdfworker.py，PDF 无法解析";
                Log("pdf worker not started: python=" + _pdfPython + " worker=" + _pdfWorkerScript);
                Bump("pdf worker missing");
                return;
            }
            try
            {
                StopPdfWorker();
                if (string.IsNullOrEmpty(_pdfWork)) PreparePdfWork();
                var psi = new ProcessStartInfo
                {
                    FileName = _pdfPython,
                    Arguments = "\"" + _pdfWorkerScript + "\" --source \"" + _pdfSource +
                                "\" --work \"" + _pdfWork + "\" --width " + _pdfWidth +
                                " --parent-pid " + System.Diagnostics.Process.GetCurrentProcess().Id,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardInput = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8,
                    WorkingDirectory = Path.GetDirectoryName(_pdfWorkerScript) ?? _exeDir,
                };
                _pdfWorker = Process.Start(psi);
                var startedWorker = _pdfWorker;
                _pdfIn = new StreamWriter(startedWorker.StandardInput.BaseStream, new UTF8Encoding(false))
                {
                    AutoFlush = true,
                    NewLine = "\n",
                };
                startedWorker.ErrorDataReceived += (s, e) =>
                {
                    if (!string.IsNullOrEmpty(e.Data)) Log("worker: " + e.Data);
                };
                startedWorker.BeginErrorReadLine();
                var thread = new Thread(() => ReadWorker(startedWorker)) { IsBackground = true, Name = "pdf-worker" };
                thread.Start();
                Log("pdf worker started pid=" + startedWorker.Id);
            }
            catch (Exception ex)
            {
                _pdfStatus = "启动解析进程失败：" + ex.Message;
                Log("pdf worker start failed: " + ex);
                Bump("pdf worker failed");
            }
        }

        private static void StopPdfWorker()
        {
            Process proc = null;
            StreamWriter writer = null;
            lock (WorkerLock)
            {
                writer = _pdfIn;
                _pdfIn = null;
                proc = _pdfWorker;
                _pdfWorker = null;
            }
            try
            {
                if (writer != null)
                {
                    try { writer.WriteLine("{\"cmd\":\"quit\"}"); } catch { }
                    try { writer.Dispose(); } catch { }
                }
                if (proc != null)
                {
                    try { if (!proc.HasExited) proc.Kill(); } catch { }
                    try { proc.Dispose(); } catch { }
                }
            }
            catch { }
        }

        private static bool IsInsideDirectory(string candidatePath, string rootDir)
        {
            if (string.IsNullOrEmpty(candidatePath) || string.IsNullOrEmpty(rootDir)) return false;
            try
            {
                string fullCandidate = Path.GetFullPath(candidatePath);
                string fullRoot = Path.GetFullPath(rootDir).TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
                return fullCandidate.StartsWith(fullRoot, StringComparison.OrdinalIgnoreCase);
            }
            catch
            {
                return false;
            }
        }

        private static bool IsCurrentPdfBufferFile(string filePath)
        {
            if (string.IsNullOrEmpty(filePath)) return false;
            string source, work;
            lock (PdfLock)
            {
                source = _pdfSource;
                work = _pdfWork;
            }
            if (string.IsNullOrEmpty(source) || string.IsNullOrEmpty(work)) return false;
            return IsInsideDirectory(filePath, work);
        }

        private static void ExitPdfMode()
        {
            StopPdfWorker();
            System.Threading.Tasks.TaskCompletionSource<string> waiter;
            lock (PdfLock)
            {
                PdfPages.Clear();
                PdfImages.Clear();
                PdfPending.Clear();
                PdfToc.Clear();
                _pdfSource = "";
                _pdfName = "";
                _pdfWork = "";
                _pdfTotal = 0;
                _pdfPage = 1;
                _pdfStart = 0;
                _pdfEnd = 0;
                _pdfStatus = "";
                _pdfError = "";
                _pdfOutline = "";
                waiter = _outlineWait;
                _outlineWait = null;
            }
            if (waiter != null) waiter.TrySetResult(null);
            Log("pdf mode exited");
        }

        private static bool SendWorker(string json)
        {
            lock (WorkerLock)
            {
                if (_pdfIn == null) return false;
                try
                {
                    _pdfIn.WriteLine(json);
                    return true;
                }
                catch (Exception ex)
                {
                    Log("worker write failed: " + ex.Message);
                    return false;
                }
            }
        }

        // 画布是一段连续页 [start..end]，锚点是 _pdfPage。
        // 跳转分两种：
        //   * 落点贴着画布（start-1 .. end+1 之内，或就在画布内）→ 只补缺的那几页，
        //     已加载的内容原样保留，像读小说一样一页页往后接；
        //   * 落点离画布很远（跳目录、直接跳到 26 页）→ 已加载的成了孤岛：
        //     丢掉在跑的解析任务、清空画布，在新页周围重建三页。
        private static void RequestWindow(int page, bool follow = true)
        {
            int total;
            lock (PdfLock) { total = _pdfTotal; }
            if (total > 0) page = Math.Max(1, Math.Min(total, page));

            List<int> toLoad = new List<int>();
            bool reset = false;
            int from, to;
            lock (PdfLock)
            {
                from = Math.Max(1, page - 1);
                to = total > 0 ? Math.Min(total, page + 1) : page + 1;
                if (_pdfStart == 0 || _pdfEnd == 0) reset = true;
                else if (page < _pdfStart - 1 || page > _pdfEnd + 1) reset = true;

                if (reset)
                {
                    PdfPages.Clear();
                    PdfImages.Clear();
                    PdfPending.Clear();
                    _pdfStart = from;
                    _pdfEnd = to;
                }
                else
                {
                    _pdfStart = Math.Min(_pdfStart, from);
                    _pdfEnd = Math.Max(_pdfEnd, to);
                }
                // follow=false 用于“预取”：把画布往后接一页，但锚点还停在用户正在读的那页。
                if (follow) _pdfPage = page;
                for (int p = Math.Max(_pdfStart, from); p <= Math.Min(_pdfEnd, to); p++)
                {
                    if (!PdfPages.ContainsKey(p) && !toLoad.Contains(p))
                    {
                        toLoad.Add(p);
                        PdfPending.Add(p);
                    }
                }
            }
            Log("pdf go page=" + page + " canvas=" + _pdfStart + ".." + _pdfEnd +
                 (reset ? " (reset)" : " (extend)") + (follow ? "" : " (prefetch)") +
                 " load=" + toLoad.Count);
            WriteComposed();
            Bump(reset ? "pdf canvas reset " + page : "pdf go " + page);

            // 先出原页图（几十毫秒），再逐页补文字。预取时不动左窗格的图。
            if (follow)
                SendWorker("{\"cmd\":\"render\",\"n\":" + page + ",\"width\":" + _pdfWidth + "}");
            foreach (int p in toLoad)
                SendWorker("{\"cmd\":\"page\",\"n\":" + p + "}");
        }

        private static void ReadWorker(Process worker)
        {
            try
            {
                while (true)
                {
                    if (worker == null || _pdfWorker != worker) break;
                    string line = worker.StandardOutput.ReadLine();
                    if (line == null) break;
                    if (_pdfWorker != worker || string.IsNullOrEmpty(_pdfSource)) break;
                    line = line.Trim();
                    if (line.Length == 0) continue;
                    Dictionary<string, object> data;
                    try
                    {
                        data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(line);
                    }
                    catch
                    {
                        Log("worker junk: " + line);
                        continue;
                    }
                    if (_pdfWorker != worker || string.IsNullOrEmpty(_pdfSource)) break;
                    string evt = Convert.ToString(data.ContainsKey("event") ? data["event"] : "");
                    switch (evt)
                    {
                        case "ready":
                            HandleWorkerReady(data);
                            break;
                        case "image":
                            HandleWorkerImage(data);
                            break;
                        case "page":
                            HandleWorkerPage(data);
                            break;
                        case "done":
                            Log("worker batch done " + Convert.ToString(data.ContainsKey("batch") ? data["batch"] : ""));
                            break;
                        case "error":
                            HandleWorkerError(data);
                            break;
                        case "outline":
                            HandleWorkerReply("outline", line);
                            break;
                        case "toc":
                            HandleWorkerReply("toc", line);
                            break;
                        case "raw":
                            HandleWorkerReply("raw", line);
                            break;
                        case "applied":
                            HandleWorkerReply("applied", line);
                            break;
                        case "reverted":
                            HandleWorkerReply("reverted", line);
                            break;
                        case "search":
                            HandleWorkerReply("search", line);
                            break;
                    }
                }
            }
            catch (Exception ex)
            {
                Log("worker reader stopped: " + ex.Message);
            }
            Log("worker reader exit");
        }

        private static void HandleWorkerReady(Dictionary<string, object> data)
        {
            lock (PdfLock)
            {
                _pdfTotal = ToInt(data, "total", 0);
                _pdfName = Convert.ToString(data.ContainsKey("name") ? data["name"] : _pdfName);
                PdfToc.Clear();
                object tocValue;
                if (data.TryGetValue("toc", out tocValue))
                {
                    var list = tocValue as System.Collections.IEnumerable;
                    if (list != null && !(tocValue is string))
                    {
                        foreach (object item in list)
                        {
                            var entry = item as Dictionary<string, object>;
                            if (entry != null) PdfToc.Add(entry);
                        }
                    }
                }
                _pdfStatus = "已打开 " + _pdfTotal + " 页";
                Log("pdf ready: total=" + _pdfTotal + " toc=" + PdfToc.Count);
            }
            RequestWindow(1);
        }

        private static void HandleWorkerImage(Dictionary<string, object> data)
        {
            int page = ToInt(data, "page", 0);
            string src = Convert.ToString(data.ContainsKey("src") ? data["src"] : "");
            if (page <= 0 || string.IsNullOrEmpty(src)) return;
            lock (PdfLock)
            {
                PdfImages[page] = src;
                _pdfStatus = "第 " + page + " 页 · 图片就绪";
            }
            Bump("pdf image " + page);
        }

        private static void HandleWorkerPage(Dictionary<string, object> data)
        {
            int page = ToInt(data, "page", 0);
            string markdown = Convert.ToString(data.ContainsKey("markdown") ? data["markdown"] : "");
            string kind = Convert.ToString(data.ContainsKey("kind") ? data["kind"] : "");
            if (page <= 0) return;
            bool inCanvas;
            int start, end;
            lock (PdfLock)
            {
                start = _pdfStart;
                end = _pdfEnd;
                // 落在画布外的结果直接丢掉：跳转可能已经把这块画布清了，
                // 再把旧页塞回来就成了“孤岛”，顺序全乱。
                inCanvas = page >= start && page <= end;
                if (inCanvas)
                {
                    PdfPages[page] = markdown;
                    PdfPending.Remove(page);
                }
                string how = kind == "vision" ? "看图转写" : (kind == "scan" ? "扫描件 OCR" : "文字层");
                if (inCanvas) _pdfStatus = "第 " + page + " 页已就绪（" + how + "）";
            }
            Log("pdf page " + page + " ready kind=" + kind + " len=" + markdown.Length +
                (inCanvas ? "" : " (dropped: outside canvas)"));
            if (!inCanvas) return;
            WriteComposed();
            Bump("pdf page " + page);
        }

        // 工人回的“一问一答”事件（outline / raw / applied / reverted）：
        // 只交给正在等它的那个请求，别的事件照常走各自的分支。
        private static void HandleWorkerReply(string eventName, string line)
        {
            System.Threading.Tasks.TaskCompletionSource<string> waiter;
            lock (PdfLock)
            {
                if (eventName == "outline") _pdfOutline = line;
                waiter = _outlineWaitEvent == eventName ? _outlineWait : null;
            }
            Log(eventName + " ready (" + line.Length + " bytes)");
            if (waiter != null) waiter.TrySetResult(line);
        }

        private static void HandleWorkerError(Dictionary<string, object> data)
        {
            int page = ToInt(data, "page", 0);
            string error = Convert.ToString(data.ContainsKey("error") ? data["error"] : "未知错误");
            Log("worker error page=" + page + ": " + error);
            lock (PdfLock)
            {
                _pdfStatus = "第 " + page + " 页失败：" + error;
                _pdfError = error;
                if (page > 0)
                {
                    PdfPages[page] = "*第 " + page + " 页没有解析成功：" + error + "*";
                    PdfPending.Remove(page);
                }
            }
            if (page <= 0)
            {
                // 整本书都没打开成功（路径不对、缺依赖、文件坏了）：
                // 必须写在窗口里，而不是让用户对着“正在识别”干等。
                // 纵深防御：只允许写回 PDF 缓冲目录下的文件，绝不覆盖用户自己的 Markdown。
                string targetFile;
                lock (StateLock) targetFile = _file;
                if (!IsCurrentPdfBufferFile(targetFile)) return;
                try
                {
                    string text = "## PDF 打不开\n\n" + error +
                                  "\n\n先确认文件还在原来的位置；如果是扫描件，还要确认侧车的 Python 依赖装全了。\n";
                    File.WriteAllText(targetFile, text, new UTF8Encoding(false));
                    var info = new FileInfo(targetFile);
                    lock (StateLock)
                    {
                        if (string.Equals(_file, targetFile, StringComparison.OrdinalIgnoreCase))
                        {
                            _lastTicks = info.LastWriteTimeUtc.Ticks;
                            _lastLength = info.Length;
                        }
                    }
                }
                catch (Exception ex) { Log("pdf error page write failed: " + ex.Message); }
            }
            else
            {
                WriteComposed();
            }
            Bump("pdf error " + page);
        }

        private static int ToInt(Dictionary<string, object> data, string key, int fallback)
        {
            object value;
            if (!data.TryGetValue(key, out value) || value == null) return fallback;
            int parsed;
            return int.TryParse(Convert.ToString(value), out parsed) ? parsed : fallback;
        }

        // 文字区只放**当前这一页**：一页对应一个 PDF 页，页码绝对固定，
        // 前端不需要去猜“读到哪一页”，浏览模式也不会因为内容长短变化而错位。
        // 缓存里仍然保留上一页/这一页/下一页（加载半径 3），翻页时能秒切。
        private static void WriteComposed()
        {
            string targetFile;
            lock (StateLock) targetFile = _file;
            if (!IsCurrentPdfBufferFile(targetFile)) return;
            int page, total;
            var sb = new StringBuilder();
            string body;
            lock (PdfLock)
            {
                if (string.IsNullOrEmpty(_pdfSource)) return;
                total = _pdfTotal;
                page = _pdfPage;
                PdfPages.TryGetValue(page, out body);
            }
            sb.Append("<section class=\"pg\" data-page=\"").Append(page).Append("\" data-current=\"1\">\n");
            sb.Append("<p class=\"pgmark\">第 ").Append(page);
            if (total > 0) sb.Append(" 页 · 共 ").Append(total).Append(" 页");
            sb.Append("</p>\n\n");
            if (!string.IsNullOrEmpty(body))
                sb.Append(ApplyFigureTheme(body));
            else
                sb.Append("*第 ").Append(page).Append(" 页正在识别，请稍等…*");
            sb.Append("\n</section>\n\n");
            try
            {
                if (!IsCurrentPdfBufferFile(targetFile)) return;
                string text = sb.ToString();
                string tmp = targetFile + ".tmp";
                File.WriteAllText(tmp, text, new UTF8Encoding(false));
                if (!IsCurrentPdfBufferFile(targetFile))
                {
                    try { File.Delete(tmp); } catch { }
                    return;
                }
                if (File.Exists(targetFile)) File.Delete(targetFile);
                File.Move(tmp, targetFile);
                // 自己写的文件不能让 400ms 的文件监视器再当成“外部改动”，
                // 否则每次翻页都会多一次整页重画，读屏位置就被打乱了。
                var info = new FileInfo(targetFile);
                lock (StateLock)
                {
                    if (string.Equals(_file, targetFile, StringComparison.OrdinalIgnoreCase))
                    {
                        _lastTicks = info.LastWriteTimeUtc.Ticks;
                        _lastLength = info.Length;
                    }
                }
            }
            catch (Exception ex)
            {
                Log("pdf compose failed: " + ex.Message);
            }
        }

        // 给“发命令 → 等某个事件”用：目录、取整页文字、写入校对结果都走它。
        // 一次只允许一个等待者——这些操作本来就该串行。
        private static string WaitWorker(string command, string eventName, int timeoutMs, out bool timedOut)
        {
            timedOut = false;
            var pending = new System.Threading.Tasks.TaskCompletionSource<string>();
            lock (PdfLock)
            {
                _outlineWaitEvent = eventName;
                _outlineWait = pending;
            }
            if (!SendWorker(command))
            {
                lock (PdfLock) { _outlineWait = null; }
                return null;
            }
            try
            {
                if (!pending.Task.Wait(timeoutMs))
                {
                    timedOut = true;
                    return null;
                }
                return pending.Task.Result;
            }
            catch (Exception ex)
            {
                Log("worker wait failed: " + ex.Message);
                return null;
            }
            finally
            {
                lock (PdfLock) { if (_outlineWait == pending) _outlineWait = null; }
            }
        }

        private static Response WorkerWaitResponse(Request req, string command, string eventName, int defaultWait, string timeoutMessage)
        {
            if (string.IsNullOrEmpty(_pdfSource)) return Error(409, "当前没有打开 PDF");
            int wait = defaultWait;
            string raw = BodyString(req, "wait");
            int parsed;
            if (!string.IsNullOrEmpty(raw) && int.TryParse(raw, out parsed)) wait = Math.Max(1000, parsed);
            bool timedOut;
            string reply = WaitWorker(command, eventName, wait, out timedOut);
            if (reply == null && !timedOut) return Error(409, "解析进程没有在运行");
            if (reply == null) return Error(504, timeoutMessage);
            return new Response
            {
                Status = 200,
                ContentType = "application/json; charset=utf-8",
                Body = Encoding.UTF8.GetBytes(reply),
                CacheControl = "no-store",
            };
        }

        // 目录：先看书签；书签没用（很多扫描本是“1、2、3”这种页码书签）就去 OCR 目录页。
        // 这一步可能要 OCR 一两页，所以是“发命令→等事件”，不是同步算。
        private static Response PdfOutline(Request req)
        {
            return WorkerWaitResponse(
                req,
                "{\"cmd\":\"outline\"}",
                "outline",
                90000,
                "取目录超时（扫描本的目录页要 OCR，可能比较慢）");
        }

        // 取某一页现在的 Markdown（校对前先看清楚原文）。
        private static Response PdfText(Request req)
        {
            int page;
            lock (PdfLock) { page = _pdfPage; }
            string raw = BodyString(req, "page");
            int parsed;
            if (string.IsNullOrEmpty(raw)) raw = QueryString(req, "n");
            if (!string.IsNullOrEmpty(raw) && int.TryParse(raw, out parsed) && parsed > 0) page = parsed;
            return WorkerWaitResponse(
                req,
                "{\"cmd\":\"raw\",\"n\":" + page + "}",
                "raw",
                60000,
                "取这一页文字超时");
        }

        // 写入校对过的整页：之后这一页就用这份，OCR 结果留在缓存里可回退。
        private static Response PdfApply(Request req)
        {
            if (string.IsNullOrEmpty(_pdfSource)) return Error(409, "当前没有打开 PDF");
            int page;
            lock (PdfLock) { page = _pdfPage; }
            page = ToInt(ParseBody(req), "page", page);
            string markdown = BodyString(req, "markdown");
            if (string.IsNullOrEmpty(markdown)) return Error(400, "缺少 markdown");
            string command = "{\"cmd\":\"apply\",\"n\":" + page + ",\"markdown\":" + Js(markdown) + "}";
            bool timedOut;
            string reply = WaitWorker(command, "applied", 30000, out timedOut);
            if (reply == null) return Error(timedOut ? 504 : 409, timedOut ? "写入超时" : "解析进程没有在运行");
            // 让右窗格马上按新内容重排这一页
            lock (PdfLock)
            {
                PdfPages[page] = markdown;
                if (page != _pdfPage) _pdfPage = page;
            }
            WriteComposed();
            Bump("pdf apply " + page);
            return Json(new Dictionary<string, object>
            {
                { "ok", true }, { "page", page }, { "chars", markdown.Length },
                { "note", "这一页现在用校对稿，重新翻到它也会用这份。" },
            });
        }

        // 撤销校对，回到 OCR 结果。
        private static Response PdfRevert(Request req)
        {
            if (string.IsNullOrEmpty(_pdfSource)) return Error(409, "当前没有打开 PDF");
            int page;
            lock (PdfLock) { page = _pdfPage; }
            page = ToInt(ParseBody(req), "page", page);
            bool timedOut;
            string reply = WaitWorker("{\"cmd\":\"revert\",\"n\":" + page + "}", "reverted", 20000, out timedOut);
            if (reply == null) return Error(timedOut ? 504 : 409, "撤销失败");
            lock (PdfLock) { PdfPages.Remove(page); }
            RequestWindow(page);
            return Json(new Dictionary<string, object> { { "ok", true }, { "page", page }, { "reverted", true } });
        }

        private static string QueryString(Request req, string key)
        {
            string value;
            return req.Query.TryGetValue(key, out value) ? value : null;
        }

        // 反色开关：页面和插图要一致。存进 viewer-ui.json，下次开窗还是这个选择。
        private static Response SetColor(Request req)
        {
            if (string.IsNullOrEmpty(_pdfSource)) return Error(409, "当前没有打开 PDF");
            string raw = BodyString(req, "invert");
            if (!string.IsNullOrEmpty(raw))
            {
                bool invert;
                if (bool.TryParse(raw, out invert)) _pdfInvert = invert;
            }
            else if (!string.IsNullOrEmpty(BodyString(req, "toggle")))
            {
                _pdfInvert = !_pdfInvert;
            }
            SaveZoom();
            WriteComposed();
            Bump("pdf color " + _pdfInvert);
            return PdfState();
        }

        // 插图跟着反色走：白底图在深色窗口里换 -dark.png（裁图时顺手存的），
        // 照片和彩色图没有 -dark 版本，保持原样。
        private static string ApplyFigureTheme(string markdown)
        {
            if (string.IsNullOrEmpty(markdown) || !_pdfInvert) return markdown;
            string folder;
            lock (StateLock)
            {
                folder = string.IsNullOrEmpty(_file) ? null : Path.GetDirectoryName(_file);
            }
            if (string.IsNullOrEmpty(folder)) return markdown;
            return System.Text.RegularExpressions.Regex.Replace(
                markdown,
                @"\]\((images/fig-[^)]+?)\.png\)",
                match =>
                {
                    string relative = match.Groups[1].Value + "-dark.png";
                    try
                    {
                        if (File.Exists(Path.Combine(folder, relative.Replace('/', Path.DirectorySeparatorChar))))
                            return "](" + relative + ")";
                    }
                    catch { }
                    return match.Value;
                });
        }

        // 跨页搜索：只在“已经算过的页”里找，不重新识别、不调模型。
        // 页面上先搜当前这一页（高亮跳转），没找到再来这里问一下别的页。
        private static Response PdfSearch(Request req)
        {
            if (string.IsNullOrEmpty(_pdfSource)) return Error(409, "当前没有打开 PDF");
            string query = BodyString(req, "q");
            if (string.IsNullOrEmpty(query)) return Error(400, "缺少 q");
            int limit = 20;
            string rawLimit = BodyString(req, "limit");
            int parsedLimit;
            if (!string.IsNullOrEmpty(rawLimit) && int.TryParse(rawLimit, out parsedLimit))
                limit = Math.Max(1, Math.Min(50, parsedLimit));
            string command = "{\"cmd\":\"search\",\"q\":" + Js(query) + ",\"limit\":" + limit + "}";
            bool timedOut;
            string reply = WaitWorker(command, "search", 30000, out timedOut);
            if (reply == null) return Error(timedOut ? 504 : 409, timedOut ? "搜索超时" : "解析进程没有在运行");
            return new Response
            {
                Status = 200,
                ContentType = "application/json; charset=utf-8",
                Body = Encoding.UTF8.GetBytes(reply),
                CacheControl = "no-store",
            };
        }

        // 目录页：已经确认过的（看图时标出来的）直接给；scan=true 时先去扫前若干页。
        private static Response PdfTocPages(Request req)
        {
            if (string.IsNullOrEmpty(_pdfSource)) return Error(409, "当前没有打开 PDF");
            string scan = BodyString(req, "scan");
            bool doScan = !string.IsNullOrEmpty(scan) && (scan == "1" || scan.Equals("true", StringComparison.OrdinalIgnoreCase));
            string command = doScan ? "{\"cmd\":\"findtoc\"}" : "{\"cmd\":\"toc\"}";
            bool timedOut;
            string reply = WaitWorker(command, "toc", doScan ? 120000 : 30000, out timedOut);
            if (reply == null) return Error(timedOut ? 504 : 409, timedOut ? "找目录超时" : "解析进程没有在运行");
            return new Response
            {
                Status = 200,
                ContentType = "application/json; charset=utf-8",
                Body = Encoding.UTF8.GetBytes(reply),
                CacheControl = "no-store",
            };
        }

        private static Response PdfState(Request req = null)
        {
            bool withToc = req != null && req.Query.ContainsKey("toc");
            var payload = new Dictionary<string, object>();
            lock (PdfLock)
            {
                string image;
                PdfImages.TryGetValue(_pdfPage, out image);
                payload["ok"] = true;
                payload["pdf"] = !string.IsNullOrEmpty(_pdfSource);
                payload["source"] = _pdfSource;
                payload["name"] = _pdfName;
                payload["page"] = _pdfPage;
                payload["total"] = _pdfTotal;
                payload["start"] = _pdfStart;
                payload["end"] = _pdfEnd;
                // 一页一屏：边界只看页码本身，不看缓存范围。
                payload["has_prev"] = _pdfPage > 1;
                payload["has_next"] = _pdfTotal > 0 && _pdfPage < _pdfTotal;
                payload["width"] = _pdfWidth;
                payload["pane"] = _panePercent;
                payload["invert"] = _pdfInvert;
                payload["text_zoom"] = _zoom;
                payload["image"] = image ?? "";
                payload["status"] = _pdfStatus;
                payload["error"] = _pdfError;
                if (withToc) payload["toc"] = new List<Dictionary<string, object>>(PdfToc);
                var pending = new List<int>();
                foreach (int item in PdfPending) pending.Add(item);
                payload["pending"] = pending;
                var ready = new List<int>();
                foreach (int item in PdfPages.Keys) ready.Add(item);
                ready.Sort();
                payload["ready"] = ready;
            }
            return Json(payload);
        }

        // 翻页/跳转的唯一入口：助手、页面上的按键都走这里。
        private static Response PdfGo(Request req)
        {
            if (string.IsNullOrEmpty(_pdfSource)) return Error(409, "当前没有打开 PDF");
            int page;
            lock (PdfLock) { page = _pdfPage; }
            double raw;
            page = ToInt(ParseBody(req), "page", page);
            string deltaText = BodyString(req, "delta");
            if (!string.IsNullOrEmpty(deltaText) && double.TryParse(deltaText, out raw))
                lock (PdfLock) { page = _pdfPage + (int)raw; }
            string heading = BodyString(req, "heading");
            if (!string.IsNullOrEmpty(heading))
            {
                string wanted = heading.Trim();
                lock (PdfLock)
                {
                    foreach (var entry in PdfToc)
                    {
                        string title = Convert.ToString(entry.ContainsKey("title") ? entry["title"] : "");
                        if (title.IndexOf(wanted, StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            page = ToInt(entry, "page", page);
                            break;
                        }
                    }
                }
            }
            int total;
            lock (PdfLock) { total = _pdfTotal; }
            if (total > 0) page = Math.Max(1, Math.Min(total, page));
            // follow=false：只把画布接上，锚点不动（滚动到底部时预取下一页用）。
            string followText = BodyString(req, "follow");
            bool follow = string.IsNullOrEmpty(followText) || followText == "1" || followText.Equals("true", StringComparison.OrdinalIgnoreCase);
            RequestWindow(page, follow);
            return PdfState();
        }

        private static Response PdfZoom(Request req)
        {
            int width;
            lock (PdfLock) { width = _pdfWidth; }
            string value = BodyString(req, "value");
            string action = BodyString(req, "action");
            if (!string.IsNullOrEmpty(action))
            {
                if (action == "in") width += 200;
                else if (action == "out") width -= 200;
                else if (action == "reset") width = 1400;
            }
            else
            {
                int parsed;
                if (!string.IsNullOrEmpty(value) && int.TryParse(value, out parsed)) width = parsed;
            }
            width = Math.Max(600, Math.Min(2400, width));
            lock (PdfLock) { _pdfWidth = width; }
            if (_pdfIn != null)
            {
                int page;
                lock (PdfLock) { page = _pdfPage; }
                SendWorker("{\"cmd\":\"render\",\"n\":" + page + ",\"width\":" + width + "}");
            }
            return PdfState();
        }

        private static bool IsAllowedPdfWorkerPath(string workerPath)
        {
            if (string.IsNullOrEmpty(workerPath)) return false;
            try
            {
                string full = Path.GetFullPath(workerPath);
                if (!File.Exists(full)) return false;
                if (!string.IsNullOrEmpty(_cliWorker) &&
                    string.Equals(full, Path.GetFullPath(_cliWorker), StringComparison.OrdinalIgnoreCase))
                    return true;
                if (!string.Equals(Path.GetFileName(full), "pdfworker.py", StringComparison.OrdinalIgnoreCase))
                    return false;
                string sttInstalled = Path.Combine(_dataDir, "stt");
                string sttRepo = Path.GetFullPath(Path.Combine(_exeDir, "..", "..", "stt"));
                return IsInsideDirectory(full, sttInstalled) || IsInsideDirectory(full, sttRepo);
            }
            catch
            {
                return false;
            }
        }

        private static bool IsAllowedPdfPythonPath(string pythonPath)
        {
            if (string.IsNullOrEmpty(pythonPath)) return false;
            try
            {
                string full = Path.GetFullPath(pythonPath);
                if (!File.Exists(full)) return false;
                if (!string.IsNullOrEmpty(_cliPython) &&
                    string.Equals(full, Path.GetFullPath(_cliPython), StringComparison.OrdinalIgnoreCase))
                    return true;
                string name = Path.GetFileName(full);
                if (!string.Equals(name, "python.exe", StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(name, "pythonw.exe", StringComparison.OrdinalIgnoreCase))
                    return false;
                string sttInstalled = Path.Combine(_dataDir, "stt");
                string sttRepo = Path.GetFullPath(Path.Combine(_exeDir, "..", "..", "stt"));
                string venvRepo = Path.GetFullPath(Path.Combine(_exeDir, "..", "..", ".venv"));
                return IsInsideDirectory(full, sttInstalled) ||
                       IsInsideDirectory(full, sttRepo) ||
                       IsInsideDirectory(full, venvRepo);
            }
            catch
            {
                return false;
            }
        }

        private static bool IsAllowedPdfWorkDir(string workDir)
        {
            if (string.IsNullOrEmpty(workDir)) return true;
            try
            {
                string full = Path.GetFullPath(workDir);
                if (!string.IsNullOrEmpty(_cliWork) &&
                    string.Equals(full, Path.GetFullPath(_cliWork), StringComparison.OrdinalIgnoreCase))
                    return true;
                return IsInsideDirectory(full, _dataDir);
            }
            catch
            {
                return false;
            }
        }

        private static Response PdfOpen(Request req)
        {
            string source = BodyString(req, "source");
            if (string.IsNullOrEmpty(source)) return Error(400, "缺少 source");
            if (!File.Exists(source)) return Error(404, "文件不存在：" + source);
            string python = BodyString(req, "python");
            string worker = BodyString(req, "worker");
            string work = BodyString(req, "work");
            if (!string.IsNullOrEmpty(python) && !IsAllowedPdfPythonPath(python))
                return Error(400, "不允许的 python 路径");
            if (!string.IsNullOrEmpty(worker) && !IsAllowedPdfWorkerPath(worker))
                return Error(400, "不允许的 worker 路径");
            if (!string.IsNullOrEmpty(work) && !IsAllowedPdfWorkDir(work))
                return Error(400, "不允许的 work 目录");
            if (!string.IsNullOrEmpty(python)) _pdfPython = Path.GetFullPath(python);
            if (!string.IsNullOrEmpty(worker)) _pdfWorkerScript = Path.GetFullPath(worker);
            lock (PdfLock)
            {
                PdfPages.Clear();
                PdfImages.Clear();
                PdfPending.Clear();
                PdfToc.Clear();
                _pdfTotal = 0;
                _pdfPage = 1;
                _pdfStart = 0;
                _pdfEnd = 0;
                _pdfStatus = "正在打开…";
            }
            _pdfSource = source;
            _pdfWork = string.IsNullOrEmpty(work) ? "" : Path.GetFullPath(work);
            PreparePdfWork();
            StartPdfWorker();
            if (_form != null && !_form.IsDisposed)
            {
                try
                {
                    _form.BeginInvoke((Action)(() => { _form.Text = WindowTitle(null); }));
                }
                catch { }
            }
            Bump("pdf open");
            return PdfState();
        }

        // ---------------------------------------------------------------- 接口

        private static Response CheckLocalSecurity(Request req)
        {
            // 防 DNS rebinding：Host 必须是本机回环地址 + 当前端口。
            string host = req.Header("Host");
            string expectedIp = "127.0.0.1:" + _port;
            string expectedLocal = "localhost:" + _port;
            if (string.IsNullOrEmpty(host) ||
                (!string.Equals(host, expectedIp, StringComparison.OrdinalIgnoreCase) &&
                 !string.Equals(host, expectedLocal, StringComparison.OrdinalIgnoreCase)))
            {
                return Error(403, "拒绝非本机 Host 请求");
            }

            // 防跨站请求：携带 Origin 时必须为同源。
            string origin = req.Header("Origin");
            if (!string.IsNullOrEmpty(origin))
            {
                string allowIp = "http://127.0.0.1:" + _port;
                string allowLocal = "http://localhost:" + _port;
                if (!string.Equals(origin, allowIp, StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(origin, allowLocal, StringComparison.OrdinalIgnoreCase))
                {
                    return Error(403, "拒绝跨源请求");
                }
            }

            // 拒绝 CORS 预检请求，不颁发任何 Access-Control-Allow-Origin。
            if (req.Method == "OPTIONS")
                return Error(403, "不支持跨源预检");

            // /api/* 的 POST 必须显式使用 application/json（强制浏览器走预检，拦截 text/plain CSRF）。
            if (req.Path.StartsWith("/api/", StringComparison.OrdinalIgnoreCase) && req.Method == "POST")
            {
                string ct = req.Header("Content-Type") ?? "";
                if (!ct.TrimStart().StartsWith("application/json", StringComparison.OrdinalIgnoreCase))
                    return Error(415, "POST 请求必须使用 application/json");
            }
            return null;
        }

        private static Response HandleRequest(Request req)
        {
            Response blocked = CheckLocalSecurity(req);
            if (blocked != null) return blocked;

            string path = req.Path;

            if (path == "/api/ping")
            {
                return Json(new Dictionary<string, object>
                {
                    { "ok", true }, { "app", "AleAIDoc" }, { "version", AppVersion },
                    { "pid", System.Diagnostics.Process.GetCurrentProcess().Id }, { "port", _port },
                });
            }

            if (path == "/api/pdfstate")
                return PdfState(req);

            if (path == "/api/pdfgo")
                return PdfGo(req);

            if (path == "/api/pdfzoom")
                return PdfZoom(req);

            if (path == "/api/pdfpane")
                return SetPane(req);

            if (path == "/api/pdfcolor")
                return SetColor(req);

            if (path == "/api/pdfoutline")
                return PdfOutline(req);

            if (path == "/api/pdftext")
                return PdfText(req);

            if (path == "/api/pdfapply")
                return PdfApply(req);

            if (path == "/api/pdfrevert")
                return PdfRevert(req);

            if (path == "/api/pdfsearch")
                return PdfSearch(req);

            if (path == "/api/pdftoc")
                return PdfTocPages(req);

            if (path == "/api/pdfopen")                return PdfOpen(req);

            if (path == "/api/state")
                return Json(StatePayload());

            if (path == "/api/diag")
                return Diag();

            if (path == "/api/screenshot")
                return Screenshot();

            if (path == "/api/zoom")
                return SetZoom(req);

            if (path == "/api/text")
                return PageText();

            if (path == "/api/view")
                return ViewCall(ParseBody(req));

            if (path == "/api/link")
                return OpenLink(req);

            if (path == "/api/reload")
            {
                NavigateHome();
                return Json(new Dictionary<string, object> { { "ok", true }, { "reloaded", true } });
            }

            if (path == "/api/history")
            {
                var items = new List<object>();
                foreach (string item in History.ToArray())
                {
                    bool exists = false;
                    string mtime = "";
                    try
                    {
                        var info = new FileInfo(item);
                        exists = info.Exists;
                        if (exists) mtime = info.LastWriteTime.ToString("yyyy-MM-dd HH:mm");
                    }
                    catch { }
                    items.Add(new Dictionary<string, object>
                    {
                        { "path", item }, { "name", Path.GetFileName(item) },
                        { "exists", exists }, { "mtime", mtime },
                        { "current", string.Equals(item, _file, StringComparison.OrdinalIgnoreCase) },
                    });
                }
                return Json(new Dictionary<string, object> { { "ok", true }, { "history", items } });
            }

            if (path == "/api/doc")
                return Doc(req);

            if (path == "/api/open")
            {
                string target = BodyString(req, "path");
                if (string.IsNullOrEmpty(target)) return Error(400, "缺少 path");
                if (!File.Exists(target)) return Error(404, "文件不存在：" + target);
                ExitPdfMode();
                SetFile(target, true);
                return Json(StatePayload());
            }

            if (path == "/api/close")
            {
                Log("close requested by api");
                _closing = true;
                ThreadPool.QueueUserWorkItem(_ =>
                {
                    Thread.Sleep(200);
                    try
                    {
                        if (_form != null && !_form.IsDisposed) _form.BeginInvoke((Action)(() => _form.Close()));
                        else Environment.Exit(0);
                    }
                    catch { Environment.Exit(0); }
                });
                return Json(new Dictionary<string, object> { { "ok", true }, { "closing", true } });
            }

            if (path == "/" || path == "/index.html")
                return StaticFile("index.html");

            if (path.StartsWith("/vendor/"))
                return StaticFile(path.TrimStart('/'));

            // 文档自己的相对资源（images/xxx.png 之类）从当前文件所在目录取。
            Response asset = ServeDocumentFile(path);
            if (asset != null) return asset;

            if (path.EndsWith(".js") || path.EndsWith(".css") ||
                path.EndsWith(".woff2") || path.EndsWith(".png") || path.EndsWith(".svg"))
                return StaticFile(path.TrimStart('/'));

            return Error(404, "未知路径 " + path);
        }

        // 只允许取当前文档目录下面的文件，拦住 ../ 之类的越界。
        private static Response ServeDocumentFile(string urlPath)
        {
            string directory;
            lock (StateLock)
            {
                directory = string.IsNullOrEmpty(_file) ? null : Path.GetDirectoryName(_file);
            }
            if (string.IsNullOrEmpty(directory)) return null;
            try
            {
                string relative = urlPath.TrimStart('/').Replace('/', Path.DirectorySeparatorChar);
                if (relative.Length == 0) return null;
                string root = Path.GetFullPath(directory).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
                string full = Path.GetFullPath(Path.Combine(directory, relative));
                if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase)) return null;
                if (!File.Exists(full)) return null;
                return new Response
                {
                    Status = 200,
                    ContentType = Mime(Path.GetExtension(full)),
                    Body = File.ReadAllBytes(full),
                    CacheControl = "no-cache",
                };
            }
            catch
            {
                return null;
            }
        }

        // 只读体检：页面自己数一遍渲染出了什么，助手据此确认“真的渲染出来了”，
        // 而不是靠猜。脚本是固定的，不接受外部传入，避免变成一个后门。
        private const string DiagScript =
            "(function(){" +
            "var q=function(s){return document.querySelectorAll(s).length};" +
            "var heads=[];" +
            "document.querySelectorAll('#doc h1,#doc h2,#doc h3,#doc h4,#doc h5,#doc h6').forEach(function(h,i){" +            "if(i<40)heads.push(h.tagName+':'+h.textContent.trim().slice(0,80));});" +
            "return JSON.stringify({" +
            "katex:q('.katex'),displayMath:q('.katex-display')," +
            "codeBlocks:q('pre code'),highlighted:q('pre code .hljs-keyword,pre code .hljs-string,pre code .hljs-title,pre code .hljs-comment')," +
            "tables:q('table'),headings:heads,links:q('a'),images:q('img'),lists:q('li')," +
            "textLength:(document.body.innerText||'').length," +
            "scrollHeight:document.body.scrollHeight," +
            "title:document.getElementById('title').textContent," +
            "status:document.getElementById('status').textContent" +
            "});})()";

        private static Response Diag()
        {
            if (_apiOnly) return Error(409, "当前是无窗口模式");
            if (!_webReady || _view == null) return Error(409, "窗口还没准备好");

            var outcome = RunScript(DiagScript, 4000);
            if (outcome.Error != null) return Error(500, outcome.Error.Message);
            if (outcome.Value == null) return Error(504, "页面没有回应");

            return new Response
            {
                Status = 200,
                ContentType = "application/json; charset=utf-8",
                Body = Encoding.UTF8.GetBytes(outcome.Value),
                CacheControl = "no-store",
            };
        }

        // 把窗口里“看到的东西”直接导成 PNG。比抓屏稳：不受遮挡、缩放和焦点影响。
        private static Response Screenshot()
        {
            if (_apiOnly) return Error(409, "当前是无窗口模式");
            if (!_webReady || _view == null) return Error(409, "窗口还没准备好");

            var pending = new System.Threading.Tasks.TaskCompletionSource<byte[]>();
            _form.BeginInvoke((Action)(() =>
            {
                try
                {
                    var buffer = new MemoryStream();
                    var task = _view.CoreWebView2.CapturePreviewAsync(
                        CoreWebView2CapturePreviewImageFormat.Png, buffer);
                    task.ContinueWith(t =>
                    {
                        try
                        {
                            if (t.IsFaulted)
                                pending.TrySetException(t.Exception != null ? t.Exception.GetBaseException() : new Exception("截图失败"));
                            else
                                pending.TrySetResult(buffer.ToArray());
                        }
                        catch (Exception ex) { pending.TrySetException(ex); }
                        finally { try { buffer.Dispose(); } catch { } }
                    });
                }
                catch (Exception ex) { pending.TrySetException(ex); }
            }));

            try
            {
                if (!pending.Task.Wait(6000)) return Error(504, "截图超时");
                return new Response
                {
                    Status = 200,
                    ContentType = "image/png",
                    Body = pending.Task.Result,
                    CacheControl = "no-store",
                };
            }
            catch (Exception ex)
            {
                return Error(500, "截图失败：" + ex.GetBaseException().Message);
            }
        }

        // 页面的“问答接口”：position / outline / text / scroll 都在 app.js 里实现，
        // 宿主只负责把参数递进去、把 JSON 递回来。助手据此知道读到哪、这一页是什么，
        // 不用往窗口里注入按键。
        private static Dictionary<string, object> ParseBody(Request req)
        {
            if (req.Body == null || req.Body.Length == 0) return new Dictionary<string, object>();
            try
            {
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(
                    Encoding.UTF8.GetString(req.Body));
                return data ?? new Dictionary<string, object>();
            }
            catch
            {
                return new Dictionary<string, object>();
            }
        }

        private static Response ViewCall(Dictionary<string, object> args)
        {
            if (_apiOnly) return Error(409, "当前是无窗口模式");
            if (!_webReady || _view == null) return Error(409, "窗口还没准备好");

            string argsJson = new JavaScriptSerializer().Serialize(args);
            var outcome = RunScript("window.aleDocCall(" + Js(argsJson) + ")", 8000);
            if (outcome.Error != null) return Error(500, outcome.Error.Message);
            if (outcome.Value == null) return Error(504, "页面没有回应");

            return new Response
            {
                Status = 200,
                ContentType = "application/json; charset=utf-8",
                Body = Encoding.UTF8.GetBytes(outcome.Value),
                CacheControl = "no-store",
            };
        }

        private static Response PageText()
        {
            return ViewCall(new Dictionary<string, object>
            {
                { "action", "text" }, { "scope", "all" },
            });
        }

        private class ScriptOutcome
        {
            public string Value;
            public Exception Error;
        }

        // 在 UI 线程上跑一段网页脚本，等结果回来。绝不能阻塞 UI 线程等自己。
        private static ScriptOutcome RunScript(string script, int timeoutMs)
        {
            var outcome = new ScriptOutcome();
            if (!_webReady || _view == null || _form == null)
            {
                outcome.Error = new InvalidOperationException("窗口还没准备好");
                return outcome;
            }

            var pending = new System.Threading.Tasks.TaskCompletionSource<string>();
            try
            {
                _form.BeginInvoke((Action)(() =>
                {
                    try
                    {
                        var task = _view.CoreWebView2.ExecuteScriptAsync(script);
                        task.ContinueWith(t =>
                        {
                            if (t.IsFaulted)
                                pending.TrySetException(t.Exception != null ? t.Exception.GetBaseException() : new Exception("脚本失败"));
                            else
                                pending.TrySetResult(t.Result);
                        });
                    }
                    catch (Exception ex) { pending.TrySetException(ex); }
                }));
            }
            catch (Exception ex)
            {
                outcome.Error = ex;
                return outcome;
            }

            try
            {
                if (!pending.Task.Wait(timeoutMs))
                {
                    outcome.Error = new TimeoutException("页面脚本超时");
                    return outcome;
                }
                string raw = pending.Task.Result;
                outcome.Value = new JavaScriptSerializer().Deserialize<string>(raw);
            }
            catch (Exception ex)
            {
                outcome.Error = ex.GetBaseException();
            }
            return outcome;
        }

        private static Response Doc(Request req)
        {
            string path;
            long rev;
            int zoom;
            lock (StateLock) { path = _file; rev = _rev; zoom = _zoom; }

            // 版本号要带上缩放：只改字号时 rev 不变，如果 ETag 只看 rev，
            // 页面就会一直拿 304，永远看不到新字号。
            string etag = "\"" + rev + "-" + zoom + "\"";
            string ifNone = req.Header("If-None-Match");
            if (ifNone != null && ifNone.Trim() == etag)
            {
                var notModified = new Response { Status = 304, ContentType = "application/json" };
                notModified.Headers["ETag"] = etag;
                return notModified;
            }

            var payload = new Dictionary<string, object>
            {
                { "ok", true }, { "file", path },
                { "name", DisplayName() },
                { "rev", rev }, { "updated", _lastChange },
                { "zoom", _zoom },
            };

            if (string.IsNullOrEmpty(path) || !File.Exists(path))
            {
                payload["markdown"] = "";
                payload["missing"] = true;
            }
            else if (IsBinaryDocument(path))
            {
                // 把 PDF/Office 文件当成 Markdown 读，等于每 500 毫秒读几兆二进制，
                // 页面上还会出现一堆乱码。正解是走 read_pdf 或 convert_document。
                payload["markdown"] =
                    "## 这不是文本文件\n\n" +
                    "`" + Path.GetFileName(path) + "` 是 " +
                    Path.GetExtension(path).TrimStart('.').ToUpperInvariant() +
                    " 文件，不能用 Markdown 直接渲染。\n\n" +
                    "- PDF：用助手的 read_pdf 打开（左边原页、右边文字，可翻页、跳章节）。\n" +
                    "- Word/Excel/PPT：用 convert_document。\n";
                payload["binary"] = true;
            }
            else
            {
                string text;
                bool truncated;
                long mtime;
                ReadText(path, out text, out truncated, out mtime);
                payload["markdown"] = text;
                payload["truncated"] = truncated;
                payload["mtime"] = mtime;
                payload["mtime_text"] = DateTimeOffset.FromUnixTimeMilliseconds(mtime).LocalDateTime.ToString("yyyy-MM-dd HH:mm:ss");
            }

            var response = Json(payload);
            response.Headers["ETag"] = etag;
            response.Headers["Cache-Control"] = "no-store";
            return response;
        }

        // 这些扩展名不是文本：读进来只会得到乱码，还白占内存。
        private static bool IsBinaryDocument(string path)
        {
            string extension = (Path.GetExtension(path) ?? "").ToLowerInvariant();
            switch (extension)
            {
                case ".pdf":
                case ".doc":
                case ".docx":
                case ".xls":
                case ".xlsx":
                case ".ppt":
                case ".pptx":
                case ".odt":
                case ".ods":
                case ".odp":
                case ".epub":
                    return true;
                default:
                    return false;
            }
        }

        private static void ReadText(string path, out string text, out bool truncated, out long mtimeMs)
        {
            truncated = false;
            var info = new FileInfo(path);
            mtimeMs = (long)(info.LastWriteTimeUtc - new DateTime(1970, 1, 1)).TotalMilliseconds;
            byte[] bytes = File.ReadAllBytes(path);
            if (bytes.LongLength > MaxDocBytes)
            {
                Array.Resize(ref bytes, (int)MaxDocBytes);
                truncated = true;
            }
            text = Decode(bytes);
        }

        private static string Decode(byte[] bytes)
        {
            int start = 0;
            if (bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF) start = 3;
            try
            {
                return new UTF8Encoding(false, true).GetString(bytes, start, bytes.Length - start);
            }
            catch
            {
                try
                {
                    return Encoding.GetEncoding("gb18030").GetString(bytes, start, bytes.Length - start);
                }
                catch
                {
                    return Encoding.UTF8.GetString(bytes, start, bytes.Length - start);
                }
            }
        }

        private static Dictionary<string, object> StatePayload()
        {
            string path;
            long rev;
            lock (StateLock) { path = _file; rev = _rev; }
            var history = new List<string>(History);
            return new Dictionary<string, object>
            {
                { "ok", true }, { "file", path },
                { "name", DisplayName() },
                { "rev", rev }, { "updated", _lastChange },
                { "hwnd", _hwnd.ToInt64() },
                { "hwnd_hex", _hwnd == IntPtr.Zero ? "" : _hwnd.ToString("X") },
                { "pid", System.Diagnostics.Process.GetCurrentProcess().Id },
                { "port", _port }, { "webview_ready", _webReady },
                { "zoom", _zoom },
                { "history", history },
                { "pdf", !string.IsNullOrEmpty(_pdfSource) },
                { "pdf_source", _pdfSource },
                { "pdf_page", _pdfPage },
                { "pdf_total", _pdfTotal },
                { "window_title", WindowTitle(null) },
            };
        }

        private static Response StaticFile(string relative)
        {
            try
            {
                relative = relative.Replace('/', Path.DirectorySeparatorChar);
                string full = Path.GetFullPath(Path.Combine(_webDir, relative));
                if (!full.StartsWith(Path.GetFullPath(_webDir), StringComparison.OrdinalIgnoreCase))
                    return Error(403, "forbidden");
                if (!File.Exists(full)) return Error(404, "missing " + relative);
                return new Response
                {
                    Status = 200,
                    ContentType = Mime(Path.GetExtension(full)),
                    Body = File.ReadAllBytes(full),
                    CacheControl = "no-store",
                };
            }
            catch (Exception ex)
            {
                return Error(500, ex.Message);
            }
        }

        private static string Mime(string ext)
        {
            switch (ext.ToLowerInvariant())
            {
                case ".html": return "text/html; charset=utf-8";
                case ".js": return "application/javascript; charset=utf-8";
                case ".css": return "text/css; charset=utf-8";
                case ".woff2": return "font/woff2";
                case ".woff": return "font/woff";
                case ".ttf": return "font/ttf";
                case ".png": return "image/png";
                case ".jpg":
                case ".jpeg": return "image/jpeg";
                case ".gif": return "image/gif";
                case ".webp": return "image/webp";
                case ".bmp": return "image/bmp";
                case ".svg": return "image/svg+xml";
                case ".json": return "application/json; charset=utf-8";
                default: return "application/octet-stream";
            }
        }

        private static Response Json(object payload)
        {
            return new Response
            {
                Status = 200,
                ContentType = "application/json; charset=utf-8",
                Body = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(payload)),
                CacheControl = "no-store",
            };
        }

        private static Response Error(int status, string message)
        {
            var response = Json(new Dictionary<string, object> { { "ok", false }, { "error", message } });
            response.Status = status;
            return response;
        }

        private static string BodyString(Request req, string key)
        {
            if (req.Body == null || req.Body.Length == 0) return null;
            try
            {
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(
                    Encoding.UTF8.GetString(req.Body));
                if (data != null && data.ContainsKey(key) && data[key] != null)
                    return Convert.ToString(data[key]);
            }
            catch { }
            return null;
        }

        private static string GetText(string url, int timeoutMs)
        {
            var request = (HttpWebRequest)WebRequest.Create(url);
            request.Timeout = timeoutMs;
            request.Proxy = null;
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
                return reader.ReadToEnd();
        }

        private static string PostJson(string url, string json, int timeoutMs)
        {
            var request = (HttpWebRequest)WebRequest.Create(url);
            request.Method = "POST";
            request.ContentType = "application/json; charset=utf-8";
            request.Timeout = timeoutMs;
            request.Proxy = null;
            byte[] body = Encoding.UTF8.GetBytes(json);
            request.ContentLength = body.Length;
            using (var stream = request.GetRequestStream()) stream.Write(body, 0, body.Length);
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
                return reader.ReadToEnd();
        }

        private static string Js(string value)
        {
            return new JavaScriptSerializer().Serialize(value);
        }

        private static void Log(string message)
        {
            try
            {
                lock (LogLock)
                {
                    File.AppendAllText(_logPath,
                        DateTime.Now.ToString("HH:mm:ss.fff") + " " + message + Environment.NewLine,
                        new UTF8Encoding(false));
                }
            }
            catch { }
        }
    }
}
