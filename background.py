"""Run data-only work outside Qt's GUI thread."""
from functools import cache

from PySide6.QtCore import QTimer


@cache
def _workers():
    from concurrent.futures import ThreadPoolExecutor
    return ThreadPoolExecutor(max_workers=4, thread_name_prefix="moye")


def background(owner, operation, done, failed):
    """Never call Qt objects from a worker. Deleting owner drops the timer callback."""
    future = _workers().submit(operation)

    def check():
        if not future.done():
            QTimer.singleShot(40, owner, check)
            return
        try:
            result = future.result()
        except Exception as error:
            failed(str(error))
        else:
            done(result)

    QTimer.singleShot(20, owner, check)
