using System;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class Program
{
    private const string ProductHost = "appassets.example";
    private const string Loader = "WebView2Loader.dll";
    private const string Page = "index.html";

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "--verify-package")
        {
            return Hash(ReadResource(Page)) == args[1]
                && ReadResource(Loader).Length > 0
                && ReadResource("Microsoft.Web.WebView2.Core.dll").Length > 0
                && ReadResource("Microsoft.Web.WebView2.WinForms.dll").Length > 0 ? 0 : 2;
        }

        AppDomain.CurrentDomain.AssemblyResolve += ResolveLibrary;
        try
        {
            return OpenProduct();
        }
        catch (Exception error)
        {
            ShowStartupError(error);
            return 1;
        }
    }

    private static Assembly ResolveLibrary(object sender, ResolveEventArgs args)
    {
        var name = new AssemblyName(args.Name).Name;
        if (name == "Microsoft.Web.WebView2.Core" || name == "Microsoft.Web.WebView2.WinForms")
            return Assembly.Load(ReadResource(name + ".dll"));
        return null;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int OpenProduct()
    {
        var page = ReadResource(Page);
        var loader = ReadResource(Loader);
        string root;
        try
        {
            root = PrepareFiles(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), page, loader);
        }
        catch (UnauthorizedAccessException)
        {
            try { root = PrepareFiles(Path.GetTempPath(), page, loader); }
            catch (UnauthorizedAccessException) { root = PrepareFiles(AppDomain.CurrentDomain.BaseDirectory, page, loader); }
        }
        CoreWebView2Environment.SetLoaderDllFolderPath(Path.Combine(root, CacheId(loader)));

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        var exitCode = 0;
        using (var window = new Form())
        using (var view = new WebView2())
        {
            window.Text = "应用程序";
            window.StartPosition = FormStartPosition.CenterScreen;
            window.ClientSize = new Size(1060, 780);
            window.MinimumSize = new Size(520, 480);
            view.Dock = DockStyle.Fill;
            window.Controls.Add(view);
            window.Shown += async delegate
            {
                try
                {
                    var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(root, "profile"));
                    await view.EnsureCoreWebView2Async(environment);
                    var core = view.CoreWebView2;
                    core.SetVirtualHostNameToFolderMapping(ProductHost, Path.Combine(root, "content"), CoreWebView2HostResourceAccessKind.DenyCors);
                    core.Settings.AreHostObjectsAllowed = false;
                    core.Settings.IsWebMessageEnabled = false;
                    core.Settings.AreDevToolsEnabled = false;
                    core.NavigationStarting += (sender, args) => { args.Cancel = !IsProductPage(args.Uri); };
                    core.FrameNavigationStarting += (sender, args) => { args.Cancel = !IsProductPage(args.Uri); };
                    core.NewWindowRequested += (sender, args) => { args.Handled = true; };
                    core.PermissionRequested += (sender, args) => { args.State = CoreWebView2PermissionState.Deny; };
                    core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All, CoreWebView2WebResourceRequestSourceKinds.All);
                    core.WebResourceRequested += (sender, args) =>
                    {
                        Uri uri;
                        if (Uri.TryCreate(args.Request.Uri, UriKind.Absolute, out uri)
                            && (IsProductPage(args.Request.Uri) || uri.Scheme == "data" || uri.Scheme == "blob")) return;
                        args.Response = environment.CreateWebResourceResponse(null, 403, "Offline application", "");
                    };
                    core.DocumentTitleChanged += (sender, args) => { window.Text = core.DocumentTitle; };
                    core.Navigate("https://" + ProductHost + "/" + Page);
                }
                catch (Exception error)
                {
                    exitCode = 1;
                    ShowStartupError(error);
                    window.Close();
                }
            };
            Application.Run(window);
        }
        return exitCode;
    }

    private static string PrepareFiles(string parent, byte[] page, byte[] loader)
    {
        var root = Path.Combine(parent, "WorkflowApps", CacheId(page));
        var content = Directory.CreateDirectory(Path.Combine(root, "content")).FullName;
        var runtime = Directory.CreateDirectory(Path.Combine(root, CacheId(loader))).FullName;
        WriteResourceFile(Path.Combine(content, Page), page);
        WriteResourceFile(Path.Combine(runtime, Loader), loader);
        return root;
    }

    private static bool IsProductPage(string address)
    {
        Uri uri;
        return Uri.TryCreate(address, UriKind.Absolute, out uri)
            && uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort && uri.Host == ProductHost;
    }

    private static void ShowStartupError(Exception error)
    {
        Console.Error.WriteLine(error);
        var help = error is WebView2RuntimeNotFoundException ? "请安装 Microsoft Edge WebView2 Runtime。\n\n" : "";
        MessageBox.Show(help + error.Message,
            "应用启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }

    private static byte[] ReadResource(string name)
    {
        using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
        using (var destination = new MemoryStream())
        {
            if (source == null) throw new InvalidDataException("Missing package resource: " + name);
            source.CopyTo(destination);
            return destination.ToArray();
        }
    }

    private static string Hash(byte[] data)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
    }

    private static string CacheId(byte[] data)
    {
        return Hash(data).Substring(0, 24);
    }

    private static void WriteResourceFile(string path, byte[] bytes)
    {
        if (File.Exists(path))
        {
            if (Hash(File.ReadAllBytes(path)) != Hash(bytes)) throw new InvalidDataException(path);
            return;
        }
        var temporary = Path.Combine(Path.GetDirectoryName(path), Path.GetRandomFileName());
        try
        {
            File.WriteAllBytes(temporary, bytes);
            try { File.Move(temporary, path); }
            catch (IOException)
            {
                if (!File.Exists(path) || Hash(File.ReadAllBytes(path)) != Hash(bytes)) throw;
            }
        }
        finally { File.Delete(temporary); }
    }
}
