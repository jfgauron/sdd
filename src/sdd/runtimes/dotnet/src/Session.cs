// What a test says to `sdd test`, which sees everything that leaves the program. See
// "The session protocol" in docs/development.md of sdd.

using System.Collections;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sdd.Ir;

namespace Sdd;

/// <summary>What one test says to the session.</summary>
/// <param name="test">The name of the test.</param>
/// <param name="root">The project root.</param>
/// <param name="specs">The absolute paths of the specs.</param>
/// <param name="requirements">What the test shows, as "feature:FR-001".</param>
/// <param name="alone">If no other test may run beside it.</param>
internal sealed class Talk(
    string test, string root, string[] specs, IReadOnlyList<string> requirements, bool alone)
{
    private static int _count;

    // Two fixtures in one process can have a test with the same name.
    private readonly string _test = $"{test} #{Interlocked.Increment(ref _count)}";
    private readonly object _lock = new();
    private readonly object _entry = new();
    private readonly List<string> _problems = [];
    private readonly List<Answer> _unchecked = [];
    private bool _alone = alone;
    private bool _asked;

    /// <summary>If sdd looked at a use of a contract.</summary>
    public bool Looked { get; private set; }

    /// <summary>If the test is of a role that was refused.</summary>
    public bool Denied { get; set; }

    /// <summary>Why side effects cannot be proven in this run, or null.</summary>
    public static string? NotSeen()
    {
        if (Session is not null)
        {
            return null;
        }
        return Environment.GetEnvironmentVariable("SDD_UNSEEN") is { Length: > 0 } why
            ? why
            : "run the tests with `sdd test`: nobody saw what this test did";
    }

    private static string? Session =>
        Environment.GetEnvironmentVariable("SDD_SESSION") is { Length: > 0 } directory ? directory : null;

    /// <summary>Wait until the test can run.</summary>
    public void Enter() => Gate.Enter(_alone);

    public void Leave() => Gate.Leave(_alone);

    /// <summary>
    /// Send one request; a problem fails the test, also if the test catches the exception.
    /// Without a session, interfaces work, and nobody sees side effects.
    /// </summary>
    public JsonObject Ask(string step, JsonObject request)
    {
        try
        {
            return Send(step, request);
        }
        catch (SddFailure problem)
        {
            Add(problem);
            throw;
        }
    }

    private JsonObject Send(string step, JsonObject request)
    {
        if (step is "begin" or "prepare")
        {
            RunAlone();
        }
        if (Session is not { } session)
        {
            switch (step)
            {
                case "begin" or "end":
                    return [];
                case "service":
                    throw new SddFailure($"a test uses the service `{request["service"]}`: {NotSeen()}");
            }
            request["step"] = step;
            return SddCli.Ask(root, specs, request);
        }
        lock (_lock)
        {
            _asked = true;
            Looked |= step is "begin" or "prepare" or "exchange";
        }
        request["do"] = step;
        request["test"] = _test;
        request["specs"] = new JsonArray([.. specs.Select(s => (JsonNode)s)]);
        request["requirements"] = new JsonArray([.. requirements.Select(r => (JsonNode)r)]);
        if (step is "exchange" or "prepare")
        {
            var environ = new JsonObject();
            foreach (DictionaryEntry variable in Environment.GetEnvironmentVariables())
            {
                environ[(string)variable.Key] = (string?)variable.Value;
            }
            request["environ"] = environ;
        }
        try
        {
            return AskSession(session, request);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            throw new SddFailure($"cannot talk to `sdd test`: {e.Message}");
        }
    }

    private void RunAlone()
    {
        lock (_entry)
        {
            if (!_alone)
            {
                Gate.Leave(alone: false);
                Gate.Enter(alone: true);
                _alone = true;
            }
        }
    }

    /// <summary>End the test: what sdd found, or null if the test never asked anything.</summary>
    public JsonObject? Finish() => _asked ? Send("finish", new JsonObject { ["denied"] = Denied }) : null;

    /// <summary>Remember a problem, so that a test that catches it fails too.</summary>
    public void Add(SddFailure problem)
    {
        lock (_lock)
        {
            _problems.Add(problem.Message);
        }
    }

    /// <summary>Remember an answer until the test checks it.</summary>
    public Answer Add(Answer answer)
    {
        lock (_lock)
        {
            _unchecked.Add(answer);
        }
        return answer;
    }

    public void Checked(Answer answer)
    {
        lock (_lock)
        {
            _unchecked.Remove(answer);
        }
    }

    /// <summary>The problems that the test did not show, and the answers that it never checked.</summary>
    public List<string> Unseen()
    {
        lock (_lock)
        {
            var forgotten = requirements.Count == 0 ? [] : _unchecked.Select(answer =>
                $"`{answer.Name}` was used, but its outcome was never checked: add .Expect(...)");
            return _problems.Concat(forgotten).Distinct().ToList();
        }
    }

    /// <summary>Take a free place of the session, write one line there and read one line.</summary>
    private static JsonObject AskSession(string session, JsonObject request)
    {
        var line = Encoding.UTF8.GetBytes(request.ToJsonString() + "\n");
        var claimed = Claim(session);
        try
        {
            var place = Path.GetDirectoryName(claimed)!;
            using (var ask = Open(Path.Combine(place, "ask"), FileAccess.Write))
            {
                ask.Write(line);
            }
            using var answer = new StreamReader(Open(Path.Combine(place, "answer"), FileAccess.Read));
            return Read(answer.ReadLine() ?? "", "sdd test");
        }
        finally
        {
            File.Delete(claimed);
        }
    }

    private static FileStream Open(string pipe, FileAccess access) =>
        new(pipe, FileMode.Open, access, FileShare.ReadWrite, bufferSize: 0);

    private static string Claim(string session)
    {
        var places = Directory.GetDirectories(session).Where(p => int.TryParse(Path.GetFileName(p), out _)).ToList();
        for (var deadline = DateTime.UtcNow.AddMinutes(10); DateTime.UtcNow < deadline; Thread.Sleep(10))
        {
            foreach (var place in places)
            {
                var claimed = Path.Combine(place, "claimed");
                try
                {
                    new FileStream(claimed, FileMode.CreateNew, FileAccess.Write).Dispose();
                    return claimed;
                }
                catch (IOException e) when (e is not DirectoryNotFoundException)
                {
                    // Another test has it.
                }
            }
        }
        throw new SddFailure("`sdd test` does not answer");
    }

    /// <summary>Read an answer of sdd; its problem fails the test.</summary>
    public static JsonObject Read(string json, string command)
    {
        JsonObject answer;
        try
        {
            answer = (JsonObject)JsonNode.Parse(json)!;
        }
        catch (Exception e) when (e is JsonException or InvalidCastException)
        {
            throw new SddFailure($"cannot read the answer of `{command}`: {e.Message}");
        }
        return answer["ok"]?.GetValue<bool>() == true
            ? answer
            : throw new SddFailure(IrDocument.Str(answer["problem"]));
    }
}

/// <summary>
/// sdd sees what the test process does, not which thread does it for which test. So while it looks
/// at a function, no other spec test runs in this process. Tests of interfaces run beside each other,
/// and go on while a function waits: one can wait for something that another one does.
/// </summary>
internal static class Gate
{
    private static readonly object Lock = new();
    private static int _together;
    private static bool _alone;

    public static void Enter(bool alone)
    {
        lock (Lock)
        {
            if (!alone)
            {
                while (_alone)
                {
                    Monitor.Wait(Lock);
                }
                _together++;
                return;
            }
            while (_alone || _together > 0)
            {
                Monitor.Wait(Lock);
            }
            _alone = true;
        }
    }

    public static void Leave(bool alone)
    {
        lock (Lock)
        {
            if (alone)
            {
                _alone = false;
            }
            else
            {
                _together--;
            }
            Monitor.PulseAll(Lock);
        }
    }
}

/// <summary>What arrived at a service: a call has an operation, a request and a body; an event has a name and a body.</summary>
public sealed record Received(string? Operation, string? Request, string? Event, JsonNode? Body);

/// <summary>
/// A service of tests/wiring.yaml. Get one with <c>ctx.Service("name")</c>. What a test does there is
/// its setup, not a side effect.
/// </summary>
public sealed class Service
{
    private readonly string _name;
    private readonly Talk _talk;
    private readonly JsonSerializerOptions _json;

    internal Service(string name, Talk talk, JsonSerializerOptions json)
    {
        _name = name;
        _talk = talk;
        _json = json;
    }

    /// <summary>Where the test can prepare or read it.</summary>
    public string Address() => IrDocument.Str(Ask([])["address"]);

    /// <summary>
    /// Say what a fake answers in this test: <c>Answer("charge", new { status = 402 })</c>. With
    /// several, each request gets the next one; the last one is for all that follow.
    /// </summary>
    public void Answer(string operation, params object[] answers) => Ask(new JsonObject
    {
        ["operation"] = operation,
        ["answers"] = new JsonArray(
            [.. answers.Select(a => ContractGuard.ToJson(a, "answer", _json)?.DeepClone())]),
    });

    /// <summary>What arrived in this test.</summary>
    public IReadOnlyList<Received> Received() =>
        IrDocument.Array(Ask(new JsonObject { ["received"] = true })["received"])
            .Select(one => new Received(
                one!["operation"]?.GetValue<string>(), one["request"]?.GetValue<string>(),
                one["event"]?.GetValue<string>(), one["body"]))
            .ToList();

    private JsonObject Ask(JsonObject request)
    {
        request["service"] = _name;
        return _talk.Ask("service", request);
    }
}
