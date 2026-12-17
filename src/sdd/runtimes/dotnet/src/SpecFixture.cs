// NUnit integration: every spec test is an NUnit test case named after it.

using System.Runtime.ExceptionServices;
using NUnit.Framework;
using NUnit.Framework.Internal;

namespace Sdd;

/// <summary>
/// Base class of a project's spec tests. Subclass it and configure the runner:
/// <code>
/// public class SpecTests : SpecFixture&lt;SpecTests&gt;
/// {
///     protected override Runner Configure(Runner runner) => runner
///         .Specs("spec")
///         .Strict()
///         .Rule("BR-001", row => new { status = Approve(row.Get&lt;long&gt;("total_cents")) })
///         .Test("FR-001", PlaceOrderForInStockItems);
/// }
/// </code>
/// `sdd test` then runs one test per decision-table row, state, performance budget,
/// authorization cell and registered test, then `sdd::coverage`. The one that ends last prints the
/// coverage report and fails when strict mode fails: that is `sdd::coverage`, unless NUnit runs the
/// tests in parallel and starts it earlier.
/// </summary>
[TestFixture]
public abstract class SpecFixture<TSelf> where TSelf : SpecFixture<TSelf>, new()
{
    private const string ConfigurationTest = "sdd::configuration";
    private const string CoverageTest = "sdd::coverage";
    private const int CoverageCase = -2;
    private static readonly HashSet<int> Ended = [];
    private static int _reported;
    private static readonly Lazy<(Suite? Suite, string? Error)> Session = new(Load);

    /// <summary>Configure the specs, bindings and requirement tests. Called once, on a fresh instance.</summary>
    protected abstract Runner Configure(Runner runner);

    private static (Suite?, string?) Load()
    {
        try
        {
            return (new TSelf().Configure(new Runner()).Build(), null);
        }
        catch (SddConfigurationException e)
        {
            return (null, e.Message);
        }
    }

    /// <summary>The test cases (NUnit's TestCaseSource).</summary>
    public static IEnumerable<TestCaseData> SpecCases()
    {
        var (suite, error) = Session.Value;
        if (suite is null)
        {
            yield return new TestCaseData(-1).SetName(ConfigurationTest).SetDescription(error ?? "");
            yield break;
        }
        for (var i = 0; i < suite.Cases.Count; i++)
        {
            yield return new TestCaseData(i).SetName(suite.Cases[i].Name);
        }
        // Last, so it sees every outcome: strict mode is a verdict on the whole run, and a
        // failing test case is the only failure `dotnet test` counts in its summary.
        // When the tests run in parallel, NUnit starts a case like this one after those.
        var coverage = new TestCaseData(CoverageCase).SetName(CoverageTest);
        coverage.Properties.Set(PropertyNames.ParallelScope, ParallelScope.None);
        yield return coverage;
    }

    [TestCaseSource(nameof(SpecCases))]
    public void Spec(int test)
    {
        var (suite, error) = Session.Value;
        if (suite is null)
        {
            Assert.Fail($"sdd: {error}");
            return;
        }
        var (outcome, failure) = test == CoverageCase ? (Outcome.Passed, null) : suite.Run(suite.Cases[test]);
        if (EndsLast(suite, test) && PrintCoverage(suite) is { StrictFailed: true })
        {
            Assert.Fail("strict: some spec items are not covered by a passing test (see the sdd spec coverage report)");
        }
        switch (outcome.Kind)
        {
            case OutcomeKind.Skipped:
                Assert.Ignore(outcome.Message);
                break;
            case OutcomeKind.Failed when failure is SddFailure:
                Assert.Fail(outcome.Message);
                break;
            case OutcomeKind.Failed when failure is not null:
                ExceptionDispatchInfo.Capture(failure).Throw();
                break;
        }
    }

    /// <summary>If all other test cases ended. NUnit does not always run `sdd::coverage` last.</summary>
    private static bool EndsLast(Suite suite, int test)
    {
        lock (Ended)
        {
            return Ended.Add(test) && Ended.Count == suite.Cases.Count + 1;
        }
    }

    /// <summary>Prints the coverage report when tests were filtered out of the run.</summary>
    [OneTimeTearDown]
    public void SpecCoverage()
    {
        var (suite, _) = Session.Value;
        if (suite is not null)
        {
            PrintCoverage(suite);
        }
    }

    /// <summary>
    /// Prints the coverage report (to standard error, which `dotnet test` shows) once per run.
    /// Strict mode is enforced only when every case ran.
    /// </summary>
    private static Report? PrintCoverage(Suite suite)
    {
        if (suite.Ran == 0 || Interlocked.Exchange(ref _reported, 1) == 1)
        {
            return null;
        }
        return suite.Finish(partial: suite.Ran < suite.Cases.Count, Console.Error);
    }
}
