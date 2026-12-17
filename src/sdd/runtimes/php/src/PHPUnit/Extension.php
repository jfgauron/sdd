<?php

declare(strict_types=1);

namespace Sdd\PHPUnit;

use PHPUnit\Event\Application\Finished as ApplicationFinished;
use PHPUnit\Event\Application\FinishedSubscriber as ApplicationFinishedSubscriber;
use PHPUnit\Event\Code\Test;
use PHPUnit\Event\Code\TestMethod;
use PHPUnit\Event\Test\Errored;
use PHPUnit\Event\Test\ErroredSubscriber;
use PHPUnit\Event\Test\Failed;
use PHPUnit\Event\Test\FailedSubscriber;
use PHPUnit\Event\Test\MarkedIncomplete;
use PHPUnit\Event\Test\MarkedIncompleteSubscriber;
use PHPUnit\Event\Test\Passed;
use PHPUnit\Event\Test\PassedSubscriber;
use PHPUnit\Event\Test\Skipped;
use PHPUnit\Event\Test\SkippedSubscriber;
use PHPUnit\Runner\Extension\Extension as PHPUnitExtension;
use PHPUnit\Runner\Extension\Facade;
use PHPUnit\Runner\Extension\ParameterCollection;
use PHPUnit\TextUI\Configuration\Configuration;
use Sdd\Outcome;

/**
 * Records the outcome of every spec test, prints the coverage report at the end of the
 * run and, in strict mode, fails the run when a spec item has no passing test (unless
 * tests were filtered). Register it in phpunit.xml:
 * `<extensions><bootstrap class="Sdd\PHPUnit\Extension"/></extensions>`.
 */
final class Extension implements PHPUnitExtension
{
    public function bootstrap(Configuration $configuration, Facade $facade, ParameterCollection $parameters): void
    {
        Observe::start();
        Session::$extension = true;
        Session::$partial = $configuration->hasFilter()
            || $configuration->hasExcludeFilter()
            || $configuration->hasGroups()
            || $configuration->hasExcludeGroups()
            || $configuration->hasTestsCovering()
            || $configuration->hasTestsUsing()
            || $configuration->hasCliArguments()
            || $configuration->includeTestSuite() !== ''
            || $configuration->excludeTestSuite() !== '';

        ParaTest::start();

        $record = static function (Test $test, Outcome $outcome): void {
            if (!$test instanceof TestMethod) {
                return;
            }
            $data = $test->testData();
            $dataSet = $data->hasDataFromDataProvider() ? $data->dataFromDataProvider()->dataSetName() : null;
            Session::record($test->className(), $test->methodName(), $dataSet, $outcome);
        };

        $facade->registerSubscribers(
            new class ($record) implements PassedSubscriber {
                public function __construct(private readonly \Closure $record)
                {
                }

                public function notify(Passed $event): void
                {
                    ($this->record)($event->test(), Outcome::passed());
                }
            },
            new class ($record) implements FailedSubscriber {
                public function __construct(private readonly \Closure $record)
                {
                }

                public function notify(Failed $event): void
                {
                    ($this->record)($event->test(), Outcome::failed($event->throwable()->message()));
                }
            },
            new class ($record) implements ErroredSubscriber {
                public function __construct(private readonly \Closure $record)
                {
                }

                public function notify(Errored $event): void
                {
                    ($this->record)($event->test(), Outcome::failed($event->throwable()->message()));
                }
            },
            new class ($record) implements SkippedSubscriber {
                public function __construct(private readonly \Closure $record)
                {
                }

                public function notify(Skipped $event): void
                {
                    ($this->record)($event->test(), Outcome::skipped($event->message()));
                }
            },
            new class ($record) implements MarkedIncompleteSubscriber {
                public function __construct(private readonly \Closure $record)
                {
                }

                public function notify(MarkedIncomplete $event): void
                {
                    ($this->record)($event->test(), Outcome::skipped($event->throwable()->message()));
                }
            },
            new class () implements ApplicationFinishedSubscriber {
                public function notify(ApplicationFinished $event): void
                {
                    if (ParaTest::isWorker()) {
                        ParaTest::keep();
                        return;
                    }
                    $exit = Extension::finish($event->shellExitCode());
                    if ($exit !== $event->shellExitCode()) {
                        exit($exit);
                    }
                }
            },
        );
    }

    /** Print the coverage report (and configuration errors); returns the run's exit code. */
    public static function finish(int $exitCode): int
    {
        foreach (Session::$errors as $message) {
            fwrite(STDERR, "\nsdd: {$message}\n");
            $exitCode = $exitCode === 0 ? 2 : $exitCode;
        }
        foreach (Session::$plans as $class => $plan) {
            $report = $plan->report(
                Session::$outcomes[$class] ?? [],
                Session::$covers[$class] ?? [],
                $exitCode !== 0,
                Session::$partial,
            );
            echo $report->render();
            if ($report->strictFailed) {
                $exitCode = 1;
            }
        }
        return $exitCode;
    }
}
