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
                if (running != null && !string.IsNullOrEmpty(file))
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
            if (string.IsNullOrEmpty(_file))
                return "AleAI 文档窗口";
            string name = Path.GetFileName(_file);
            return "AleAI 文档 — " + name;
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
            }
            catch (Exception ex) { Log("zoom load failed: " + ex.Message); }
        }

        private static void SaveZoom()
        {
            try
            {
                if (string.IsNullOrEmpty(_uiPath)) return;
                var data = new Dictionary<string, object> { { "zoom", _zoom } };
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

        // ---------------------------------------------------------------- 接口

        private static Response HandleRequest(Request req)
        {
            string path = req.Path;

            if (path == "/api/ping")
            {
                return Json(new Dictionary<string, object>
                {
                    { "ok", true }, { "app", "AleAIDoc" }, { "version", AppVersion },
                    { "pid", System.Diagnostics.Process.GetCurrentProcess().Id }, { "port", _port },
                });
            }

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
                { "name", string.IsNullOrEmpty(path) ? "" : Path.GetFileName(path) },
                { "rev", rev }, { "updated", _lastChange },
                { "zoom", _zoom },
            };

            if (string.IsNullOrEmpty(path) || !File.Exists(path))
            {
                payload["markdown"] = "";
                payload["missing"] = true;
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
                { "name", string.IsNullOrEmpty(path) ? "" : Path.GetFileName(path) },
                { "rev", rev }, { "updated", _lastChange },
                { "hwnd", _hwnd.ToInt64() },
                { "hwnd_hex", _hwnd == IntPtr.Zero ? "" : _hwnd.ToString("X") },
                { "pid", System.Diagnostics.Process.GetCurrentProcess().Id },
                { "port", _port }, { "webview_ready", _webReady },
                { "zoom", _zoom },
                { "history", history },
                { "window_title", string.IsNullOrEmpty(path) ? "AleAI 文档窗口" : "AleAI 文档 — " + Path.GetFileName(path) },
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
