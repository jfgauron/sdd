using System.Diagnostics;
using System.Text;
using System.Text.Json.Nodes;

namespace Sdd;

/// <summary>Runs the sdd CLI.</summary>
internal static class SddCli
{
    /// <summary>
    /// Run `sdd command specs` in <paramref name="root"/>, with <paramref name="input"/> as its stdin.
    /// <paramref name="cannotRun"/> makes the exception when it does not start.
    /// </summary>
    public static (int Status, string Stdout, string Stderr) Run(
        string root, string command, string[] specs, string input, Func<string, Exception> cannotRun)
    {
        var bin = Environment.GetEnvironmentVariable("SDD_BIN") is { Length: > 0 } b ? b : "sdd";
        var utf8 = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);
        var start = new ProcessStartInfo(bin, [command, .. specs])
        {
            WorkingDirectory = root,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardInputEncoding = utf8,
            StandardOutputEncoding = utf8,
            StandardErrorEncoding = utf8,
            UseShellExecute = false,
        };
        Process process;
        try
        {
            process = Process.Start(start) ?? throw new InvalidOperationException("no process started");
        }
        catch (Exception e)
        {
            throw cannotRun($"cannot run `{bin} {command}`: {e.Message}");
        }
        using (process)
        {
            // Read both while writing: a full pipe would block both processes.
            var stdout = process.StandardOutput.ReadToEndAsync();
            var stderr = process.StandardError.ReadToEndAsync();
            try
            {
                process.StandardInput.Write(input);
                process.StandardInput.Close();
            }
            catch (IOException)
            {
                // It ended without reading its input: its exit status tells why.
            }
            process.WaitForExit();
            return (process.ExitCode, stdout.Result, stderr.Result);
        }
    }

    /// <summary>Send one request to `sdd exchange`; its problem fails the test.</summary>
    public static JsonObject Ask(string root, string[] specs, JsonObject request)
    {
        var (status, stdout, stderr) = Run(
            root, "exchange", specs, request.ToJsonString(),
            problem => new SddFailure($"`sdd exchange` failed: {problem}"));
        if (status != 0)
        {
            throw new SddFailure($"`sdd exchange` failed: exit status {status}\n{stderr.Trim()}");
        }
        return Talk.Read(stdout, "sdd exchange");
    }
}
