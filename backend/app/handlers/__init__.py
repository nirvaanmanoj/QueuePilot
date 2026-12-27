"""Job handlers. Importing this package registers every built-in handler."""

from app.handlers import (
    documents,  # noqa: E402,F401  (registers document.process)
    tasks,  # noqa: E402,F401  (registers text.analyse, data.clean, web.check)
    testing,  # noqa: E402,F401  (registers demo.* handlers)
)
from app.handlers.registry import (
    JobContext,
    PermanentError,
    get_handler,
    handler,
    registered_job_types,
)

__all__ = ["JobContext", "PermanentError", "get_handler", "handler", "registered_job_types"]
