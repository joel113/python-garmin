"""Process-wide Garmin request exclusion shared by UI and CLI commands."""
from contextlib import contextmanager


class GarminFetchBusy(Exception):
    pass


@contextmanager
def fetch_lock(context):
    import fcntl
    path=context.settings.database_path.with_suffix('.garmin-fetch.lock')
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a') as stream:
        try:
            fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise GarminFetchBusy('Another Garmin download is already running.') from None
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
