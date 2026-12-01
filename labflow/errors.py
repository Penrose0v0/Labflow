"""Exception types with stable exit codes."""


class LabflowError(Exception):
    """Base error. Printed as `error: <message>`; exit code 1."""

    exit_code = 1


class ConfigError(LabflowError):
    """Invalid or missing configuration; exit code 2."""

    exit_code = 2


class ConnectionFailed(LabflowError):
    """SSH could not reach the server; exit code 3."""

    exit_code = 3


class RemoteCommandError(LabflowError):
    """A remote helper script failed (not the user's command)."""

    exit_code = 1


class SyncError(LabflowError):
    """rsync failed; exit code 4."""

    exit_code = 4
