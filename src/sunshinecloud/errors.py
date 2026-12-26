"""Typed platform errors and stable machine-readable error codes."""


class SunshineCloudError(RuntimeError):
    code = "platform_error"
    exit_code = 1


class ConfigurationError(SunshineCloudError, ValueError):
    code = "configuration_error"


class PermissionDeniedError(SunshineCloudError):
    code = "permission_denied"


class OperationError(SunshineCloudError):
    code = "operation_failed"


class NotInstalledError(SunshineCloudError):
    code = "not_installed"


class UnsupportedApplicationError(SunshineCloudError):
    code = "unsupported_application"
