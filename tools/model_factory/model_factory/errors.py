"""Errors that end a command, each with its own process exit code."""


class FactoryError(Exception):
    exit_code = 1


class InputError(FactoryError):
    """The source file is missing, broken or uses something we cannot read."""
    exit_code = 3


class ConfigError(FactoryError):
    """The conversion config is invalid."""
    exit_code = 4


class DesignError(ConfigError):
    """A design does not make sense: unknown references, impossible shapes, claims its source cannot support."""


class OutputError(FactoryError):
    """The output directory cannot be written or would overwrite something."""
    exit_code = 5


class ValidationError(FactoryError):
    """An asset violates the schema or its references are inconsistent."""
    exit_code = 6


class ResourceError(FactoryError):
    """This computer cannot finish the job, though the input is fine."""


class NotImplementedYet(FactoryError):
    """The spec asks for it, but a later stage delivers it."""
    exit_code = 7


#: Returned by `convert` when the asset was written but is below the quality thresholds.
EXIT_NEEDS_REVIEW = 10
