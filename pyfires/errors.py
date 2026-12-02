"""Ошибки, которые можно безопасно показать пользователю."""


class UserError(Exception):
    """Ошибка с понятным человеку текстом (HTTP 400)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status