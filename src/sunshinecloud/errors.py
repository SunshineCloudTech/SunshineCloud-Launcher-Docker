class SunshineCloudError(RuntimeError):
    pass


class NotInstalledError(SunshineCloudError):
    pass


class UnsupportedApplicationError(SunshineCloudError):
    pass
