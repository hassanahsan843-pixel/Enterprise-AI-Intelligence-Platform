"""How a pipeline problem is treated. Anything else raised by a stage is retried."""


class PermanentError(Exception):
    """Retrying cannot help. The version is marked failed with this code."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


class Rejected(PermanentError):
    """The file itself is unacceptable. It is moved to quarantine."""
