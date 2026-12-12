using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static int Main(string[] args)
    {
        bool verify = args.Length == 1 && args[0] == "--verify";
        string root = Path.GetFullPath(AppDomain.CurrentDomain.BaseDirectory);
        string dataDirectory = Path.Combine(root, "data");
        string logPath = Path.Combine(dataDirectory, "enola.log");
        string addressFile = Path.Combine(dataDirectory, "running.url");

        try
        {
            Directory.CreateDirectory(dataDirectory);
            using (Mutex instance = new Mutex(false, InstanceName(root)))
            {
                if (!TakeOwnership(instance))
                {
                    if (verify)
                        throw new InvalidOperationException("ENOLA is already running from this folder.");
                    Reopen(addressFile);
                    return 0;
                }

                try
                {
                    using (Backend backend = new Backend(root, dataDirectory, logPath))
                    {
                        backend.WaitUntilReady();
                        if (verify)
                            return 0;

                        File.WriteAllText(addressFile, backend.Address.AbsoluteUri);
                        RunTray(backend, dataDirectory);
                    }
                }
                finally
                {
                    File.Delete(addressFile);
                    instance.ReleaseMutex();
                }
            }
            return 0;
        }
        catch (Exception error)
        {
            if (verify)
                Console.Error.WriteLine(error.Message);
            else
                MessageBox.Show(error.Message + "\n\nLog file\n" + logPath, "ENOLA", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static string InstanceName(string root)
    {
        using (SHA256 hash = SHA256.Create())
        {
            byte[] path = Encoding.UTF8.GetBytes(root.ToUpperInvariant());
            return @"Local\ENOLA-" + BitConverter.ToString(hash.ComputeHash(path)).Replace("-", "");
        }
    }

    private static bool TakeOwnership(Mutex instance)
    {
        try
        {
            return instance.WaitOne(0);
        }
        catch (AbandonedMutexException)
        {
            return true;
        }
    }

    private static void Reopen(string addressFile)
    {
        Stopwatch timer = Stopwatch.StartNew();
        while (timer.Elapsed < TimeSpan.FromSeconds(15))
        {
            if (File.Exists(addressFile))
            {
                Uri address;
                if (Uri.TryCreate(File.ReadAllText(addressFile).Trim(), UriKind.Absolute, out address)
                    && address.Scheme == "http" && address.Host == "127.0.0.1"
                    && address.UserInfo.Length == 0 && address.Query.Length == 0 && address.Fragment.Length == 0
                    && Regex.IsMatch(address.AbsolutePath, @"^/enola-[a-f0-9]{32}/$")
                    && Backend.IsReady(address))
                {
                    Open(address.AbsoluteUri);
                    return;
                }
            }
            Thread.Sleep(250);
        }
        throw new InvalidOperationException("ENOLA is already starting. Try opening it again in a moment.");
    }

    private static void Open(string destination)
    {
        using (Process opened = Process.Start(new ProcessStartInfo(destination) { UseShellExecute = true })) { }
    }

    private static void RunTray(Backend backend, string dataDirectory)
    {
        Application.EnableVisualStyles();
        using (ApplicationContext app = new ApplicationContext())
        using (ContextMenuStrip menu = new ContextMenuStrip())
        using (NotifyIcon tray = new NotifyIcon())
        using (System.Windows.Forms.Timer watch = new System.Windows.Forms.Timer())
        {
            menu.Items.Add("Open ENOLA", null, (sender, eventArgs) => Open(backend.Address.AbsoluteUri));
            menu.Items.Add("Open data folder", null, (sender, eventArgs) => Open(dataDirectory));
            menu.Items.Add("Exit ENOLA", null, (sender, eventArgs) => app.ExitThread());
            tray.Text = "ENOLA";
            tray.Icon = SystemIcons.Application;
            tray.ContextMenuStrip = menu;
            tray.DoubleClick += (sender, eventArgs) => Open(backend.Address.AbsoluteUri);
            tray.Visible = true;
            watch.Interval = 1000;
            watch.Tick += (sender, eventArgs) =>
            {
                if (backend.HasExited)
                    app.ExitThread();
            };
            watch.Start();
            Open(backend.Address.AbsoluteUri);
            Application.Run(app);
        }
    }
}

internal sealed class Backend : IDisposable
{
    private readonly Process process;
    private readonly StreamWriter log;
    public Uri Address { get; private set; }
    public bool HasExited { get { return process.HasExited; } }

    public Backend(string root, string dataDirectory, string logPath)
    {
        string runtime = Path.Combine(root, "runtime", "python.exe");
        string appDirectory = Path.Combine(root, "app");
        if (!File.Exists(runtime) || !File.Exists(Path.Combine(appDirectory, "app.py")))
            throw new InvalidOperationException("Extract the complete ENOLA ZIP before opening ENOLA.exe.");

        TcpListener listener = new TcpListener(IPAddress.Loopback, 0);
        int port;
        try
        {
            listener.Start();
            port = ((IPEndPoint)listener.LocalEndpoint).Port;
        }
        finally
        {
            listener.Stop();
        }

        string basePath = "enola-" + Guid.NewGuid().ToString("N");
        Address = new Uri("http://127.0.0.1:" + port + "/" + basePath + "/");
        ProcessStartInfo start = new ProcessStartInfo(runtime);
        start.Arguments = "-m streamlit run app.py --server.address=127.0.0.1 --server.headless=true"
            + " --server.port=" + port + " --server.baseUrlPath=" + basePath;
        start.WorkingDirectory = appDirectory;
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        start.EnvironmentVariables["ENOLA_MODE"] = "local";
        start.EnvironmentVariables["ENOLA_AUTH_MODE"] = "local";
        start.EnvironmentVariables["ENOLA_SQLITE_PATH"] = Path.Combine(dataDirectory, "enola_studio.db");
        start.EnvironmentVariables["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false";

        log = new StreamWriter(logPath, false, Encoding.UTF8) { AutoFlush = true };
        process = new Process { StartInfo = start };
        process.OutputDataReceived += WriteLine;
        process.ErrorDataReceived += WriteLine;
        bool started = false;
        try
        {
            started = process.Start();
            if (!started)
                throw new InvalidOperationException("ENOLA could not start the bundled Python runtime.");
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
        }
        catch
        {
            if (started)
                Dispose();
            else
            {
                process.Dispose();
                log.Dispose();
            }
            throw;
        }
    }

    private void WriteLine(object sender, DataReceivedEventArgs args)
    {
        if (args.Data != null)
        {
            lock (log)
                log.WriteLine(args.Data);
        }
    }

    public void WaitUntilReady()
    {
        Stopwatch timer = Stopwatch.StartNew();
        while (!HasExited && timer.Elapsed < TimeSpan.FromSeconds(30))
        {
            if (IsReady(Address) && !HasExited)
                return;
            Thread.Sleep(200);
        }
        throw new InvalidOperationException("ENOLA could not start its local server.");
    }

    public static bool IsReady(Uri address)
    {
        try
        {
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(new Uri(address, "_stcore/health"));
            request.Proxy = null;
            request.AllowAutoRedirect = false;
            request.Timeout = 600;
            request.ReadWriteTimeout = 600;
            using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
            using (StreamReader body = new StreamReader(response.GetResponseStream()))
                return response.StatusCode == HttpStatusCode.OK && body.ReadToEnd() == "ok";
        }
        catch (WebException)
        {
            return false;
        }
    }

    public void Dispose()
    {
        try
        {
            if (!process.HasExited)
            {
                try { process.Kill(); }
                catch (InvalidOperationException) { if (!process.HasExited) throw; }
            }
            process.WaitForExit();
        }
        finally
        {
            process.Dispose();
            log.Dispose();
        }
    }
}
