"""Error types for Night Watch.

`ApiError` is the only error type the HTTP layer translates into a JSON body
(`{"error": "<code>"}` with the error's own status code).
"""


class ApiError(Exception):
    """An error that maps to a 4xx JSON response.

    Args:
        status: HTTP status code to send back (400 or 409).
        code: machine-readable error code, e.g. "MISSING_FIELD".
    """

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code
