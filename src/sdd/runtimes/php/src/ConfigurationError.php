<?php

declare(strict_types=1);

namespace Sdd;

/** The specs cannot be loaded, or a binding/test refers to something that is not in them. */
final class ConfigurationError extends \RuntimeException
{
}
