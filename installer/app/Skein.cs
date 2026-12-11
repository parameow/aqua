// Skein.exe: the Skein app on Windows. The installer's shortcuts open this.
//
// It starts Skein's server (python\python.exe -m skein ui, hidden: commands Skein runs share its
// windowless console, so nothing flashes up) and shows the app in a window of its own with
// WebView2, the browser engine built into Windows. Closing the window quits Skein. Links to other
// sites open in your browser. Without WebView2 (some older Windows 10 PCs) it opens Skein in your
// browser instead, with a small window to quit it.
//
// What the server prints, and what this window does, goes to ~/.skein/ui.log.
// Built by installer\build.ps1 with the C# compiler that comes with Windows (C# 5: no $"" strings).

using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Win32;

static class Program
{
    [STAThread]
    static int Main()
    {
        bool first;
        using (var mutex = new Mutex(true, "Local\\Skein-app-window", out first))
        {
            if (!first)
            {
                SkeinApp.ShowOtherWindow();
                return 0;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            return new SkeinApp().Run();
        }
    }
}

class SkeinApp
{
    const int Port = 8642;
    static readonly string Origin = "http://127.0.0.1:" + Port;

    readonly string dir = AppDomain.CurrentDomain.BaseDirectory;
    readonly string home = SkeinHome();
    readonly object logLock = new object();
    Process server;          // the server this window started (null: one that was already running)
    volatile bool quitting;
    Form form;
    WebView2 web;
    bool dark;

    public int Run()
    {
        TrimLog();
        Log("Skein.exe starting from " + dir);
        if (Ping())
        {
            Log("Skein is already running: using it.");
        }
        else if (!StartServer())
        {
            return 1;
        }
        dark = AppsUseDarkTheme();
        form = new Form();
        form.Text = "Skein";
        try { form.Icon = new Icon(Path.Combine(dir, "skein.ico")); }  // all its sizes, for the taskbar
        catch (Exception) { form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); }
        form.BackColor = dark ? Color.FromArgb(0x16, 0x1c, 0x1a) : Color.FromArgb(0xec, 0xea, 0xe3);
        form.StartPosition = FormStartPosition.Manual;
        RestoreBounds();
        form.HandleCreated += delegate { DarkTitleBar(form.Handle, dark); };
        form.FormClosing += OnClosing;
        form.Shown += delegate { StartWindow(); };
        Application.Run(form);
        return 0;
    }

    // -- the server ---------------------------------------------------------------------------

    bool StartServer()
    {
        string python = Path.Combine(dir, "python\\python.exe");
        // -I: ignore PYTHON* variables and the current folder. -u: log lines as they come.
        var info = new ProcessStartInfo(python, "-I -u -m skein ui --no-browser");
        info.UseShellExecute = false;
        info.CreateNoWindow = true;  // a console with no window, shared by everything it starts
        info.WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        info.RedirectStandardInput = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        info.StandardOutputEncoding = Encoding.Default;  // what Python writes to a pipe: the ANSI code page
        info.StandardErrorEncoding = Encoding.Default;
        try
        {
            server = new Process();
            server.StartInfo = info;
            server.EnableRaisingEvents = true;
            server.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Log(e.Data, false); };
            server.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Log(e.Data, false); };
            server.Exited += OnServerExited;
            server.Start();
            server.StandardInput.Close();
            server.BeginOutputReadLine();
            server.BeginErrorReadLine();
            Log("Started Skein's server (pid " + server.Id + ").");
            return true;
        }
        catch (Exception e)
        {
            Log("Couldn't start " + python + ": " + e.Message);
            MessageBox.Show("Skein couldn't start: " + e.Message + "\n\nTry installing Skein again.", "Skein",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
            return false;
        }
    }

    void OnServerExited(object sender, EventArgs e)
    {
        int code = -1;
        try { code = server.ExitCode; } catch (Exception) { }
        Log("Skein's server stopped (exit code " + code + ").");
        // Quitting, updating (the installer opens Skein again) or a problem it has already
        // shown in a message box: either way this window has nothing left to show.
        if (quitting) return;
        quitting = true;
        for (int i = 0; i < 100 && form != null && !form.IsHandleCreated; i++) Thread.Sleep(100);  // still opening
        try { form.BeginInvoke((MethodInvoker)delegate { if (!form.IsDisposed) form.Close(); }); } catch (Exception) { }
    }

    string Token()
    {
        try { return File.ReadAllText(Path.Combine(home, "ui-token")).Trim(); }
        catch (Exception) { return ""; }
    }

    HttpWebRequest Request(string path, string method)
    {
        var r = (HttpWebRequest)WebRequest.Create(Origin + path);
        r.Method = method;
        r.Proxy = null;
        r.Timeout = 3000;
        r.ReadWriteTimeout = 3000;
        r.Headers["X-Skein-Token"] = Token();
        return r;
    }

    bool Ping()
    {
        try
        {
            using (var r = (HttpWebResponse)Request("/api/ping", "GET").GetResponse())
                return r.StatusCode == HttpStatusCode.OK;
        }
        catch (Exception) { return false; }
    }

    // Asks the server to stop. Returns the HTTP status, or 0 if it didn't answer. On 409 (busy
    // with a reply or with your model) why says what it's doing.
    int AskToQuit(bool force, out string why)
    {
        why = "";
        try
        {
            var r = Request("/api/quit", "POST");
            r.ContentType = "application/json";
            byte[] body = Encoding.UTF8.GetBytes(force ? "{\"force\": true}" : "{}");
            r.ContentLength = body.Length;
            using (var s = r.GetRequestStream()) s.Write(body, 0, body.Length);
            using (var resp = (HttpWebResponse)r.GetResponse()) return (int)resp.StatusCode;
        }
        catch (WebException e)
        {
            var resp = e.Response as HttpWebResponse;
            if (resp == null) return 0;
            try
            {
                using (var reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                {
                    var m = Regex.Match(reader.ReadToEnd(), "\"error\":\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
                    if (m.Success) why = Regex.Unescape(m.Groups[1].Value);
                }
            }
            catch (Exception) { }
            return (int)resp.StatusCode;
        }
        catch (Exception) { return 0; }
    }

    // -- the window ---------------------------------------------------------------------------

    void StartWindow()
    {
        web = new WebView2();
        web.Dock = DockStyle.Fill;
        web.DefaultBackgroundColor = form.BackColor;
        form.Controls.Add(web);
        StartWebView();
    }

    async void StartWebView()
    {
        try
        {
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(dir, "webview"), null);
            await web.EnsureCoreWebView2Async(env);
        }
        catch (Exception e)
        {
            Log("WebView2 isn't available (" + e.GetType().Name + ": " + e.Message + "). Using the browser.");
            UseBrowserInstead();
            return;
        }
        var core = web.CoreWebView2;
        core.Settings.IsStatusBarEnabled = false;
        core.DocumentTitleChanged += delegate { form.Text = string.IsNullOrEmpty(core.DocumentTitle) ? "Skein" : core.DocumentTitle; };
        core.NewWindowRequested += delegate(object s, CoreWebView2NewWindowRequestedEventArgs e)
        {
            e.Handled = true;
            if (IsOurs(e.Uri)) core.Navigate(e.Uri); else OpenInBrowser(e.Uri);
        };
        core.NavigationStarting += delegate(object s, CoreWebView2NavigationStartingEventArgs e)
        {
            if (!IsOurs(e.Uri)) { e.Cancel = true; OpenInBrowser(e.Uri); }
        };
        core.NavigationCompleted += delegate(object s, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (core.Source.StartsWith(Origin)) Log(e.IsSuccess ? "Page loaded." : "Page didn't load: " + e.WebErrorStatus);
        };
        core.ProcessFailed += delegate(object s, CoreWebView2ProcessFailedEventArgs e)
        {
            Log("WebView2 " + e.ProcessFailedKind + ": reloading.");
            if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited ||
                e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessUnresponsive)
                core.Reload();
        };
        core.NavigateToString(LoadingPage());
        WaitForServer(delegate { core.Navigate(Origin + "/#t=" + Uri.EscapeDataString(Token())); });
    }

    // Calls then() on the window's thread once the server answers.
    void WaitForServer(MethodInvoker then)
    {
        var t = new Thread(delegate()
        {
            var until = DateTime.Now.AddSeconds(120);
            while (!quitting && DateTime.Now < until)
            {
                if (Ping())
                {
                    try { form.BeginInvoke(then); } catch (Exception) { }
                    return;
                }
                if (server != null && server.HasExited)  // it said why in a message box (and ui.log)
                {
                    quitting = true;
                    try { form.BeginInvoke((MethodInvoker)delegate { if (!form.IsDisposed) form.Close(); }); } catch (Exception) { }
                    return;
                }
                Thread.Sleep(250);
            }
            if (quitting) return;
            Log("Skein's server didn't answer within two minutes.");
            try
            {
                form.BeginInvoke((MethodInvoker)delegate
                {
                    MessageBox.Show(form, "Skein didn't start. What it said is in " + Path.Combine(home, "ui.log") + ".",
                                    "Skein", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    form.Close();
                });
            }
            catch (Exception) { }
        });
        t.IsBackground = true;
        t.Start();
    }

    static bool IsOurs(string uri)
    {
        return uri.StartsWith(Origin + "/") || uri == Origin || uri.StartsWith("data:") || uri.StartsWith("blob:") ||
               uri.StartsWith("about:");
    }

    void OpenInBrowser(string uri)
    {
        if (!(uri.StartsWith("https://") || uri.StartsWith("http://") || uri.StartsWith("mailto:"))) return;
        try { Process.Start(new ProcessStartInfo(uri) { UseShellExecute = true }); }
        catch (Exception e) { Log("Couldn't open " + uri + ": " + e.Message); }
    }

    // No WebView2 here: open Skein in the browser, and keep a small window that can quit it.
    void UseBrowserInstead()
    {
        form.Controls.Clear();
        form.Size = new Size(420, 170);
        form.FormBorderStyle = FormBorderStyle.FixedSingle;
        form.MaximizeBox = false;
        form.BackColor = SystemColors.Window;
        var text = new Label();
        text.Text = "Skein is open in your web browser.\nKeep this window open while you use it: closing it quits Skein.";
        text.Dock = DockStyle.Fill;
        text.Padding = new Padding(16);
        var open = new Button();
        open.Text = "Open Skein";
        open.AutoSize = true;
        open.Click += delegate { OpenInBrowser(Origin + "/#t=" + Uri.EscapeDataString(Token())); };
        var buttons = new FlowLayoutPanel();
        buttons.Dock = DockStyle.Bottom;
        buttons.FlowDirection = FlowDirection.RightToLeft;
        buttons.Padding = new Padding(8);
        buttons.AutoSize = true;
        buttons.Controls.Add(open);
        form.Controls.Add(text);
        form.Controls.Add(buttons);
        WaitForServer(delegate { OpenInBrowser(Origin + "/#t=" + Uri.EscapeDataString(Token())); });
    }

    void OnClosing(object sender, FormClosingEventArgs e)
    {
        SaveBounds();
        if (quitting || server == null || server.HasExited)
        {
            quitting = true;
            return;
        }
        quitting = true;  // from here the server stopping is expected
        string why;
        int status = AskToQuit(false, out why);
        if (status == 409)
        {
            var answer = MessageBox.Show(form, (why != "" ? why : "Skein is busy.") + "\n\nQuit anyway?", "Skein",
                                         MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
            if (answer != DialogResult.Yes)
            {
                quitting = false;
                e.Cancel = true;
                return;
            }
            status = AskToQuit(true, out why);
        }
        form.Hide();
        if (status != 200 || !server.WaitForExit(8000))  // not answering (still starting up?) or stuck
        {
            Log("Skein's server didn't stop by itself: ending it.");
            KillTree(server.Id);
        }
    }

    static void KillTree(int pid)
    {
        try
        {
            var info = new ProcessStartInfo("taskkill", "/T /F /PID " + pid);
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            using (var p = Process.Start(info)) p.WaitForExit(10000);
        }
        catch (Exception) { }
    }

    string LoadingPage()
    {
        string bg = dark ? "#161c1a" : "#eceae3", ink = dark ? "#8e948d" : "#555a55";
        return "<!doctype html><html><head><meta charset=\"utf-8\"><title>Skein</title></head>" +
               "<body style=\"margin:0;height:100vh;display:grid;place-items:center;background:" + bg + ";color:" + ink +
               ";font:15px 'Segoe UI',sans-serif\">Starting Skein\u2026</body></html>";
    }

    // -- window size and place, kept in webview\window.txt -------------------------------------

    string BoundsFile { get { return Path.Combine(dir, "webview\\window.txt"); } }

    void RestoreBounds()
    {
        float scale = 1;
        try { using (var g = Graphics.FromHwnd(IntPtr.Zero)) scale = g.DpiX / 96f; } catch (Exception) { }
        var area = Screen.PrimaryScreen.WorkingArea;
        form.MinimumSize = new Size((int)(480 * scale), (int)(360 * scale));
        var size = new Size(Math.Min((int)(1280 * scale), area.Width - 40), Math.Min((int)(860 * scale), area.Height - 40));
        form.Bounds = new Rectangle(area.Left + (area.Width - size.Width) / 2, area.Top + (area.Height - size.Height) / 2,
                                    size.Width, size.Height);
        try
        {
            string[] p = File.ReadAllText(BoundsFile).Trim().Split(',');
            var r = new Rectangle(int.Parse(p[0]), int.Parse(p[1]), int.Parse(p[2]), int.Parse(p[3]));
            foreach (var screen in Screen.AllScreens)
            {
                if (screen.WorkingArea.IntersectsWith(r) && r.Width >= 480 && r.Height >= 360)
                {
                    form.Bounds = r;
                    break;
                }
            }
            if (p.Length > 4 && p[4] == "max") form.WindowState = FormWindowState.Maximized;
        }
        catch (Exception) { }
    }

    void SaveBounds()
    {
        try
        {
            var r = form.WindowState == FormWindowState.Normal ? form.Bounds : form.RestoreBounds;
            Directory.CreateDirectory(Path.GetDirectoryName(BoundsFile));
            File.WriteAllText(BoundsFile, r.X + "," + r.Y + "," + r.Width + "," + r.Height +
                              (form.WindowState == FormWindowState.Maximized ? ",max" : ""));
        }
        catch (Exception) { }
    }

    // -- odds and ends --------------------------------------------------------------------------

    // Same rules as skein/config.py: SKEIN_HOME, then AQUA_HOME, then ~/.skein.
    static string SkeinHome()
    {
        string profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        foreach (var name in new[] { "SKEIN_HOME", "AQUA_HOME" })
        {
            string v = Environment.GetEnvironmentVariable(name);
            if (!string.IsNullOrEmpty(v)) return v.StartsWith("~") ? profile + v.Substring(1) : v;
        }
        string home = Path.Combine(profile, ".skein"), old = Path.Combine(profile, ".aqua");
        return !Directory.Exists(home) && Directory.Exists(old) ? old : home;
    }

    void TrimLog()
    {
        try
        {
            var f = new FileInfo(Path.Combine(home, "ui.log"));
            if (f.Exists && f.Length > 1000000) File.WriteAllText(f.FullName, "");
        }
        catch (Exception) { }
    }

    void Log(string line, bool mine = true)
    {
        lock (logLock)
        {
            try
            {
                Directory.CreateDirectory(home);
                using (var s = new FileStream(Path.Combine(home, "ui.log"), FileMode.Append, FileAccess.Write, FileShare.ReadWrite))
                using (var w = new StreamWriter(s, new UTF8Encoding(false)))
                    w.WriteLine(mine ? "[Skein.exe " + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] " + line : line);
            }
            catch (Exception) { }
        }
    }

    static bool AppsUseDarkTheme()
    {
        try
        {
            object v = Registry.GetValue("HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
                                         "AppsUseLightTheme", 1);
            return v is int && (int)v == 0;
        }
        catch (Exception) { return false; }
    }

    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);

    static void DarkTitleBar(IntPtr hwnd, bool on)
    {
        int v = on ? 1 : 0;
        try { DwmSetWindowAttribute(hwnd, 20, ref v, 4); } catch (Exception) { }  // DWMWA_USE_IMMERSIVE_DARK_MODE
    }

    [DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")]
    static extern bool ShowWindow(IntPtr hwnd, int cmd);
    [DllImport("user32.dll")]
    static extern bool IsIconic(IntPtr hwnd);

    // Skein.exe is already open: bring its window to the front instead of opening another.
    public static void ShowOtherWindow()
    {
        var me = Process.GetCurrentProcess();
        foreach (var p in Process.GetProcessesByName(me.ProcessName))
        {
            if (p.Id == me.Id || p.MainWindowHandle == IntPtr.Zero) continue;
            if (IsIconic(p.MainWindowHandle)) ShowWindow(p.MainWindowHandle, 9);  // SW_RESTORE
            SetForegroundWindow(p.MainWindowHandle);
            return;
        }
    }
}
