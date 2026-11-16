"""Safe, user-facing errors shared by persistence and HTTP services."""


class UserError(Exception):
    def __init__(self, message: str, status: int = 400):
        self.message = message
        self.status = status
        super().__init__(message)
