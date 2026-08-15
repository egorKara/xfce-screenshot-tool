class ScreenshotToolError(Exception):
    """Base class for expected, user-facing failures."""


class ConfigError(ScreenshotToolError):
    pass


class PlatformError(ScreenshotToolError):
    pass


class CaptureError(ScreenshotToolError):
    pass


class DestinationError(ScreenshotToolError):
    pass


class HotkeyError(ScreenshotToolError):
    pass


class XfceIntegrationError(ScreenshotToolError):
    pass
