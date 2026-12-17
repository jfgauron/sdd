using System.Diagnostics;
using System.Net.Http;
using System.Net.Sockets;

var port = int.Parse(args[1]);
File.ReadAllText("old.txt");
switch (args[0])
{
    case "quiet":
        Process.Start("true").WaitForExit();
        break;
    case "connect":
        try { await new HttpClient().GetStringAsync($"http://127.0.0.1:{port}/"); }
        catch (HttpRequestException) { }
        break;
    case "udp":
        new UdpClient().Send("hi"u8.ToArray(), 2, "127.0.0.1", port);
        break;
    case "late":
        new Thread(() => { Thread.Sleep(100); File.WriteAllText("late.txt", "late"); }).Start();
        break;
    case "child":
        Process.Start("sh", ["-c", "echo hi > child.txt"]).WaitForExit();
        break;
    case "outside":
        await File.WriteAllTextAsync(Environment.GetEnvironmentVariable("OUTSIDE")!, "hi");
        break;
    case "delete":
        File.Delete("old.txt");
        break;
}
Console.WriteLine("all fine");
