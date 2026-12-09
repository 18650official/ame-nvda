// 一个只服务本机的小 HTTP 服务器。
//
// 不用 HttpListener：它要注册 URL ACL（等于要管理员），而这里只需要
// 127.0.0.1 上的一个端口，TcpListener 足够，也不留下任何系统状态。

using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace AleAIDoc
{
    internal class Request
    {
        public string Method = "GET";
        public string RawPath = "/";
        public string Path = "/";
        public Dictionary<string, string> Query = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        public Dictionary<string, string> Headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        public byte[] Body = new byte[0];

        public string Header(string name)
        {
            string value;
            return Headers.TryGetValue(name, out value) ? value : null;
        }
    }

    internal class Response
    {
        public int Status = 200;
        public string ContentType = "text/plain; charset=utf-8";
        public byte[] Body = new byte[0];
        public string CacheControl = "no-store";
        public Dictionary<string, string> Headers = new Dictionary<string, string>();
    }

    internal static class Server
    {
        private static TcpListener _listener;
        private static Thread _thread;
        private static Func<Request, Response> _handler;
        private static volatile bool _stopping;

        public static int Port { get; private set; }

        public static void Start(Func<Request, Response> handler, int port)
        {
            _handler = handler;

            // 端口 0 让系统分配；显式指定时最多往下试 20 个，避免和别的程序撞车。
            Exception last = null;
            foreach (int candidate in Candidates(port))
            {
                try
                {
                    var listener = new TcpListener(IPAddress.Loopback, candidate);
                    listener.Server.SetSocketOption(SocketOptionLevel.Socket, SocketOptionName.ReuseAddress, true);
                    listener.Start(64);
                    _listener = listener;
                    Port = ((IPEndPoint)listener.LocalEndpoint).Port;
                    last = null;
                    break;
                }
                catch (Exception ex)
                {
                    last = ex;
                }
            }

            if (_listener == null)
                throw new InvalidOperationException("无法监听本地端口：" + (last == null ? "未知" : last.Message));

            _thread = new Thread(AcceptLoop) { IsBackground = true, Name = "AleAIDocHttp" };
            _thread.Start();
        }

        private static IEnumerable<int> Candidates(int port)
        {
            if (port <= 0)
            {
                yield return 0;
                yield break;
            }
            for (int i = 0; i < 20; i++) yield return port + i;
        }

        public static void Stop()
        {
            _stopping = true;
            try { if (_listener != null) _listener.Stop(); } catch { }
        }

        private static void AcceptLoop()
        {
            while (!_stopping)
            {
                TcpClient client;
                try { client = _listener.AcceptTcpClient(); }
                catch { if (_stopping) return; continue; }
                ThreadPool.QueueUserWorkItem(_ => HandleClient(client));
            }
        }

        private static void HandleClient(TcpClient client)
        {
            try
            {
                client.ReceiveTimeout = 15000;
                client.SendTimeout = 15000;
                using (client)
                using (var stream = client.GetStream())
                {
                    Request request = ReadRequest(stream);
                    if (request == null) return;
                    Response response;
                    try
                    {
                        response = _handler(request) ?? new Response { Status = 500 };
                    }
                    catch (Exception ex)
                    {
                        response = new Response
                        {
                            Status = 500,
                            ContentType = "application/json; charset=utf-8",
                            Body = Encoding.UTF8.GetBytes("{\"ok\":false,\"error\":\"" + Escape(ex.Message) + "\"}"),
                        };
                    }
                    WriteResponse(stream, request, response);
                }
            }
            catch { }
        }

        private static Request ReadRequest(NetworkStream stream)
        {
            var buffer = new MemoryStream();
            var chunk = new byte[8192];
            int headerEnd = -1;

            while (headerEnd < 0)
            {
                int read = stream.Read(chunk, 0, chunk.Length);
                if (read <= 0) return null;
                buffer.Write(chunk, 0, read);
                headerEnd = IndexOfHeaderEnd(buffer.GetBuffer(), (int)buffer.Length);
                if (buffer.Length > 256 * 1024) return null;
            }

            byte[] all = buffer.GetBuffer();
            string head = Encoding.ASCII.GetString(all, 0, headerEnd);
            string[] lines = head.Split(new[] { "\r\n" }, StringSplitOptions.None);
            if (lines.Length == 0) return null;

            string[] first = lines[0].Split(' ');
            if (first.Length < 2) return null;

            var request = new Request { Method = first[0].ToUpperInvariant() };
            string target = first[1];
            int q = target.IndexOf('?');
            request.RawPath = q >= 0 ? target.Substring(0, q) : target;
            request.Path = Uri.UnescapeDataString(request.RawPath);
            if (q >= 0) ParseQuery(target.Substring(q + 1), request);

            for (int i = 1; i < lines.Length; i++)
            {
                int colon = lines[i].IndexOf(':');
                if (colon <= 0) continue;
                request.Headers[lines[i].Substring(0, colon).Trim()] = lines[i].Substring(colon + 1).Trim();
            }

            int length = 0;
            string contentLength = request.Header("Content-Length");
            if (contentLength != null) int.TryParse(contentLength, out length);

            int bodyStart = headerEnd + 4;
            int available = (int)buffer.Length - bodyStart;
            var body = new List<byte>(Math.Max(length, 0));
            if (available > 0) body.AddRange(new ArraySegment<byte>(all, bodyStart, available));
            while (body.Count < length)
            {
                int read = stream.Read(chunk, 0, Math.Min(chunk.Length, length - body.Count));
                if (read <= 0) break;
                body.AddRange(new ArraySegment<byte>(chunk, 0, read));
            }
            request.Body = body.ToArray();
            return request;
        }

        private static void ParseQuery(string query, Request request)
        {
            foreach (string pair in query.Split('&'))
            {
                if (pair.Length == 0) continue;
                int eq = pair.IndexOf('=');
                if (eq < 0)
                {
                    request.Query[Uri.UnescapeDataString(pair)] = "";
                    continue;
                }
                string key = Uri.UnescapeDataString(pair.Substring(0, eq).Replace("+", " "));
                string value = Uri.UnescapeDataString(pair.Substring(eq + 1).Replace("+", " "));
                request.Query[key] = value;
            }
        }

        private static int IndexOfHeaderEnd(byte[] data, int length)
        {
            for (int i = 0; i + 3 < length; i++)
            {
                if (data[i] == 13 && data[i + 1] == 10 && data[i + 2] == 13 && data[i + 3] == 10)
                    return i;
            }
            return -1;
        }

        private static void WriteResponse(NetworkStream stream, Request request, Response response)
        {
            var head = new StringBuilder();
            head.Append("HTTP/1.1 ").Append(response.Status).Append(' ').Append(Reason(response.Status)).Append("\r\n");
            head.Append("Content-Type: ").Append(response.ContentType).Append("\r\n");
            head.Append("Content-Length: ").Append(response.Body.Length).Append("\r\n");
            head.Append("Cache-Control: ").Append(response.CacheControl).Append("\r\n");
            head.Append("Connection: close\r\n");
            foreach (var pair in response.Headers)
                head.Append(pair.Key).Append(": ").Append(pair.Value).Append("\r\n");
            head.Append("\r\n");

            byte[] headBytes = Encoding.ASCII.GetBytes(head.ToString());
            stream.Write(headBytes, 0, headBytes.Length);
            if (response.Body.Length > 0 && request.Method != "HEAD")
                stream.Write(response.Body, 0, response.Body.Length);
            stream.Flush();
        }

        private static string Reason(int status)
        {
            switch (status)
            {
                case 200: return "OK";
                case 304: return "Not Modified";
                case 400: return "Bad Request";
                case 403: return "Forbidden";
                case 404: return "Not Found";
                case 405: return "Method Not Allowed";
                case 409: return "Conflict";
                case 415: return "Unsupported Media Type";
                case 500: return "Internal Server Error";
                case 504: return "Gateway Timeout";
                default: return "Status";
            }
        }

        private static string Escape(string text)
        {
            return (text ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", " ").Replace("\n", " ");
        }
    }
}
