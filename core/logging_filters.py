"""Logging helpers for correlation/request IDs."""

from contextvars import ContextVar

_request_id_ctx_var: ContextVar[str] = ContextVar("request_id", default="-")


def set_request_id(value: str) -> None:
    _request_id_ctx_var.set(value or "-")


def get_request_id() -> str:
    return _request_id_ctx_var.get()


class RequestIdFilter:
    """Attach request_id attribute to every log record."""

    def filter(self, record):
        record.request_id = get_request_id()
        return True
