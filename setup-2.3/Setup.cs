using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Diagnostics;

[assembly: AssemblyTitle("Skill Updater Setup")]
[assembly: AssemblyProduct("Skill Updater")]
[assembly: AssemblyDescription("Автономная установка Skill Updater для Codex")]
[assembly: AssemblyVersion("2.3.0.0")]
[assembly: AssemblyFileVersion("2.3.0.0")]

internal static class Setup
{
    internal const string Version = "2.3.0";
    private const string Skill = "skill-updater";

    internal static string Destination()
    {
        string profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string home = Environment.GetEnvironmentVariable("CODEX_HOME");
        if (String.IsNullOrWhiteSpace(home)) home = Path.Combine(profile, ".codex");
        if (!Path.IsPathRooted(home)) throw new IOException("Проверьте значение CODEX_HOME.");
        string standard = Path.GetFullPath(Path.Combine(home, "skills", Skill));
        string external = Path.Combine(profile, ".agents", "skills", Skill);
        if (!Directory.Exists(standard) && File.Exists(Path.Combine(external, "SKILL.md"))) return external;
        return standard;
    }

    private static void ExtractResource(string folder, string name, string expected)
    {
        string path = Path.Combine(folder, name);
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
        using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None))
        using (var sha = SHA256.Create())
        {
            stream.CopyTo(file);
            file.Position = 0;
            string actual = BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "");
            if (!String.Equals(expected, actual, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Проверка контрольной суммы не пройдена. " + name);
        }
    }

    internal static string[] Install(string destination, Action<string> stage)
    {
        string temp = Path.GetFullPath(Path.GetTempPath());
        string staging = Path.Combine(temp, "SkillUpdater-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(staging);
        try
        {
            stage("Проверяем файлы установщика…");
            ExtractResource(staging, "python.zip", Hashes.Python);
            ExtractResource(staging, "git.zip", Hashes.Git);
            ExtractResource(staging, "skill.zip", Hashes.Skill);
            ExtractResource(staging, "deploy.py", Hashes.Worker);
            stage("Подготавливаем Python и Git…");
            string runtime = Path.Combine(staging, "bootstrap");
            ZipFile.ExtractToDirectory(Path.Combine(staging, "python.zip"), runtime);
            var info = new ProcessStartInfo(Path.Combine(runtime, "python.exe"), "-I -B deploy.py");
            info.WorkingDirectory = staging;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardError = true;
            info.RedirectStandardOutput = true;
            info.StandardErrorEncoding = Encoding.UTF8;
            info.StandardOutputEncoding = Encoding.UTF8;
            info.EnvironmentVariables["SKILL_SETUP_TARGET"] = destination;
            stage("Устанавливаем компоненты и проверяем запуск…");
            using (var process = Process.Start(info))
            {
                var stdout = process.StandardOutput.ReadToEndAsync();
                var stderr = process.StandardError.ReadToEndAsync();
                process.WaitForExit();
                var lines = stdout.Result.Trim().Split(new[] {'\r','\n'}, StringSplitOptions.RemoveEmptyEntries);
                if (process.ExitCode != 0 || lines.Length == 0)
                    throw new IOException(String.IsNullOrWhiteSpace(stderr.Result) ?
                        "Не удалось запустить проверку компонентов." : stderr.Result.Trim());
                return lines;
            }
        }
        finally
        {
            try
            {
                if (Directory.Exists(staging) && Directory.GetParent(staging).FullName.TrimEnd('\\') == temp.TrimEnd('\\')
                    && !File.GetAttributes(staging).HasFlag(FileAttributes.ReparsePoint))
                    Directory.Delete(staging, true);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    [STAThread]
    public static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        try
        {
            string target = Destination();
            if (args.Length == 1 && args[0] == "--quiet")
            {
                Install(target, delegate { });
                return 0;
            }
            using (var window = new SetupForm(target))
            {
                Application.Run(window);
                return window.Result;
            }
        }
        catch (Exception ex)
        {
            if (args.Length == 0) MessageBox.Show(ex.Message, "Skill Updater", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}

internal sealed class SetupForm : Form
{
    private readonly string target;
    private readonly Label heading, description, path, status, detail;
    private readonly Button primary, secondary;
    private readonly ProgressBar progress;
    private bool running, finished;
    internal int Result = 2;
    private static readonly Color Ink = Color.FromArgb(24,36,51);
    private static readonly Color Muted = Color.FromArgb(65,82,102);
    private static readonly Color Blue = Color.FromArgb(23,82,190);

    internal SetupForm(string destination)
    {
        target = destination;
        bool existing = Directory.Exists(target);
        Text = "Установка Skill Updater";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Segoe UI", 10F);
        BackColor = Color.White;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        AutoScaleDimensions = new SizeF(96,96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(602,408);
        var logo = new PictureBox { Location = new Point(32,29), Size = new Size(48,48),
            Image = Icon.ToBitmap(), SizeMode = PictureBoxSizeMode.Zoom };
        Controls.Add(logo);
        AddText("Skill Updater", 94, 23, 330, 38, 19, true, Ink);
        AddText("Версия " + Setup.Version + "   ·   Windows x64", 96, 59, 420, 24, 10, false, Muted);
        heading = AddText(existing ? "Обновление скилла Codex" : "Установка скилла Codex", 30, 101, 540, 38, 16, true, Ink);
        description = AddText(existing ? "При обновлении сохраним копию прежней версии. Если установлена версия 2.3.0, проверим её файлы." :
            "Установим скилл для текущего пользователя. В комплект входят Python и Git. Для установки интернет не требуется.",
            31, 145, 536, 62, 11, false, Muted);
        detail = AddText("Папка скилла", 32, 219, 535, 22, 10, true, Ink);
        path = AddText(target, 32, 245, 536, 50, 10, false, Muted);
        path.AutoEllipsis = true;
        status = AddText("", 32, 292, 535, 28, 10, false, Muted);
        progress = new ProgressBar { Location = new Point(34, 322), Width = 530, Height = 5,
            Style = ProgressBarStyle.Marquee, Visible = false };
        Controls.Add(progress);
        secondary = AddButton("Отмена", 280, 117, false);
        primary = AddButton(existing ? "Обновить" : "Установить", 410, 158, true);
        secondary.Click += delegate { Close(); };
        primary.Click += BeginInstall;
        AcceptButton = primary;
        CancelButton = secondary;
        FormClosing += delegate(object s, FormClosingEventArgs e) { e.Cancel = running; };
    }

    private Label AddText(string text, int x, int y, int width, int height, float size, bool bold, Color color)
    {
        var label = new Label { Text = text, Location = new Point(x,y), Size = new Size(width,height),
            ForeColor = color, UseMnemonic = false, Font = new Font("Segoe UI", size, bold ? FontStyle.Bold : FontStyle.Regular) };
        Controls.Add(label);
        return label;
    }

    private Button AddButton(string text, int x, int width, bool accent)
    {
        var button = new Button { Text = text, Location = new Point(x,342), Size = new Size(width,42),
            ForeColor = accent ? Color.White : Ink, BackColor = accent ? Blue : Color.White,
            FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand, Font = new Font("Segoe UI", 10.5F, FontStyle.Bold) };
        button.FlatAppearance.BorderColor = accent ? Blue : Color.FromArgb(204,211,222);
        Controls.Add(button);
        return button;
    }

    private async void BeginInstall(object sender, EventArgs e)
    {
        if (finished) { Close(); return; }
        if (running) return;
        running = true;
        secondary.Enabled = primary.Enabled = false;
        progress.Visible = true;
        heading.Text = "Идёт установка";
        description.Text = "Дождитесь проверки компонентов. Обычно это занимает несколько секунд.";
        try
        {
            var result = await Task.Run(() => Setup.Install(target, message =>
                Invoke(new Action(() => status.Text = message))));
            heading.Text = result[0] == "current" ? "Версия 2.3.0 уже установлена" :
                result[0] == "updated" ? "Обновление завершено" : "Установка завершена";
            description.Text = "Откройте чат Codex и напишите «Проверь обновления скиллов». Если скилл ещё не появился, перезапустите Codex.";
            if (result.Length > 1) { detail.Text = "Резервная копия"; path.Text = result[1]; }
            status.ForeColor = Color.FromArgb(16,111,82);
            status.Text = "Python, Git и Skill Updater прошли проверку.";
            finished = true;
            primary.Text = "Готово";
            secondary.Visible = false;
            Result = 0;
        }
        catch (Exception ex)
        {
            Result = 1;
            heading.Text = "Установка прервана";
            description.Text = "Проверьте сообщение об ошибке. Устраните причину и повторите установку.";
            status.Text = "";
            primary.Text = "Повторить";
            MessageBox.Show(this, ex.Message, "Skill Updater", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            running = false;
            secondary.Enabled = primary.Enabled = true;
            progress.Visible = false;
            primary.Focus();
        }
    }
}
