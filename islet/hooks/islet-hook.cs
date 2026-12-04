// Windows version of islet-hook.py, for Claude Code and Codex. Runs on every tool call, so it
// is a tiny native program instead of a packaged Python. packaging/windows/build.ps1 compiles
// it with the C# 5 compiler that is part of Windows.
// Whatever goes wrong here, it exits 0 and prints nothing: the agent then behaves
// exactly as if Islet was not installed. It never allows anything by itself.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

static class IsletHook
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFile(string name, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool WaitNamedPipe(string name, uint milliseconds);

    const uint ReadWrite = 0xC0000000, OpenExisting = 3, IdentifyOnly = 0x110000;
    const int PipeBusy = 231;

    static string PipeName()
    {
        string given = Environment.GetEnvironmentVariable("ISLET_SOCKET");
        if (!string.IsNullOrEmpty(given)) return given;
        // Keep in step with link_windows.py. Agents may scrub the environment.
        string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
        if (string.IsNullOrEmpty(local)) local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        return File.ReadAllText(Path.Combine(local, "Islet", "pipe")).Trim();
    }

    static SafeFileHandle Connect(string name)
    {
        // Anything but a pipe on this computer could be a file, or someone else's server.
        if (!name.StartsWith(@"\\.\pipe\", StringComparison.OrdinalIgnoreCase)) return null;
        for (int i = 0; i < 5; i++)
        {
            SafeFileHandle pipe = CreateFile(name, ReadWrite, 0, IntPtr.Zero, OpenExisting, IdentifyOnly, IntPtr.Zero);
            if (!pipe.IsInvalid) return pipe;
            if (Marshal.GetLastWin32Error() != PipeBusy) return null;
            WaitNamedPipe(name, 200);
        }
        return null;
    }

    static bool Contains(byte[] data, int length, byte[] what)
    {
        for (int i = Array.IndexOf(data, what[0], 0, length); i >= 0 && i + what.Length <= length; i = Array.IndexOf(data, what[0], i + 1, length - i - 1))
        {
            int j = 1;
            while (j < what.Length && data[i + j] == what[j]) j++;
            if (j == what.Length) return true;
        }
        return false;
    }

    // "reply": runs in the background after a turn and brings back the user's next message.
    static int Run(string agent, bool reply)
    {
        MemoryStream body = new MemoryStream();
        Console.OpenStandardInput().CopyTo(body);
        bool wait = reply || Contains(body.GetBuffer(), (int)body.Length, Encoding.ASCII.GetBytes("\"PermissionRequest\""));
        SafeFileHandle handle = Connect(PipeName());
        if (handle == null) return 0;
        // Events: wait for the hang-up, so they are recorded in order, but never for long.
        // Requests: once sent, wait for a decision.
        using (Timer limit = new Timer(delegate { Environment.Exit(0); }, null, 2500, Timeout.Infinite))
        using (FileStream pipe = new FileStream(handle, FileAccess.ReadWrite, 1, false))
        {
            byte[] head = Encoding.ASCII.GetBytes("{\"agent\":\"" + agent + "\",\"wait\":" + (wait ? "true" : "false") + ",\"reply\":" + (reply ? "true" : "false") + ",\"size\":" + body.Length + "}\n");
            pipe.Write(head, 0, head.Length);
            pipe.Write(body.GetBuffer(), 0, (int)body.Length);
            pipe.Flush();
            if (wait) limit.Change(Timeout.Infinite, Timeout.Infinite);
            MemoryStream answer = new MemoryStream();
            byte[] chunk = new byte[65536];
            int n;
            while ((n = pipe.Read(chunk, 0, chunk.Length)) > 0) answer.Write(chunk, 0, n);
            if (wait && answer.Length > 0)
            {
                // Claude Code wakes the session on exit code 2 and shows it what is on stderr.
                Stream output = reply ? Console.OpenStandardError() : Console.OpenStandardOutput();
                output.Write(answer.GetBuffer(), 0, (int)answer.Length);
                output.Flush();
                return reply ? 2 : 0;
            }
        }
        return 0;
    }

    static int Main(string[] args)
    {
        try { return Run(args[0], args.Length > 1 && args[1] == "reply"); } catch (Exception) { return 0; }
    }
}
