"""Parameter-free transaction diagnostics and bounded, whole-transaction retries."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import os
import random
import re
import sqlite3
import sys
import threading
import time
import uuid

LOG = logging.getLogger(__name__)
SLOW_SECONDS = 1.0
_OPERATION = ContextVar('database_operation', default=None)
_LOCK = threading.Lock()
_ACTIVE = {}
_WATCHDOG = None


def is_busy(error):
    code = getattr(error, 'sqlite_errorcode', None)
    return isinstance(error, sqlite3.OperationalError) and (
        (code is not None and code & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED))
        or 'database is locked' in str(error).lower() or 'database table is locked' in str(error).lower())


def _tag(value):
    value = str(value)
    return value if re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value) else 'redacted'


@contextmanager
def operation(name, job_id=None):
    token = _OPERATION.set((_tag(name), _tag(job_id) if job_id is not None else None))
    try:
        yield
    finally:
        _OPERATION.reset(token)


def _emit(level, event, entry, **fields):
    # Never include SQL, bound parameters, database paths, or exception text.
    LOG.log(level, 'transaction %s', json.dumps({**entry['owner'], 'time': datetime.now(timezone.utc).isoformat(),
                                               'event': event, **fields}, sort_keys=True))


def _watch():
    while True:
        time.sleep(.25)
        warnings = []
        with _LOCK:
            if not _ACTIVE:
                global _WATCHDOG
                _WATCHDOG = None
                return
            now = time.monotonic()
            for entry in _ACTIVE.values():
                started = entry.get('acquired') or entry['requested']
                if now-started >= SLOW_SECONDS and now-entry['warned'] >= max(SLOW_SECONDS, 30 if entry['warned'] else 0):
                    entry['warned'] = now
                    warnings.append((dict(entry), now-started))
        for entry, elapsed in warnings:
            _emit(logging.WARNING, 'still_running', entry, phase=entry['phase'], elapsed_ms=round(elapsed*1000))


def _start(connection, phase):
    global _WATCHDOG
    if connection._transaction_entry is not None:
        return
    label = _OPERATION.get()
    command = sys.argv[1] if len(sys.argv)>1 and sys.argv[1] in {'import','fetch','fetch-equipment','serve','export-map','export-csv'} else 'python'
    now = time.monotonic()
    entry = {'owner': {'connection': connection._transaction_id, 'pid': os.getpid(),
              'thread': threading.current_thread().name, 'command': command,
              'operation': label[0] if label else 'database.write', 'job': label[1] if label else None},
             'requested': now, 'acquired': None, 'phase': phase, 'warned': 0.0, 'wait_ms': None}
    connection._transaction_entry = entry
    with _LOCK:
        _ACTIVE[connection._transaction_id] = entry
        if _WATCHDOG is None:
            _WATCHDOG = threading.Thread(target=_watch, daemon=True, name='sqlite-transactions')
            _WATCHDOG.start()
    _emit(logging.DEBUG, 'requested', entry, phase=phase)


def _acquired(connection, measured_wait=False):
    entry = connection._transaction_entry
    if entry is None or entry['acquired'] is not None:
        return
    now = time.monotonic()
    with _LOCK:
        entry.update(acquired=now, phase='holding', warned=0.0,
                     wait_ms=round((now-entry['requested'])*1000, 3) if measured_wait else None)
    _emit(logging.DEBUG, 'acquired', entry, wait_ms=entry['wait_ms'])


def _finish(connection, outcome, error=None):
    entry = connection._transaction_entry
    if entry is None:
        return
    now = time.monotonic()
    with _LOCK:
        _ACTIVE.pop(connection._transaction_id, None)
        connection._transaction_entry = None
    elapsed = now-entry['requested']
    hold = now-entry['acquired'] if entry['acquired'] is not None else None
    level = logging.WARNING if elapsed >= SLOW_SECONDS or error is not None else logging.DEBUG
    wait_ms=entry['wait_ms'] if entry['wait_ms'] is not None else round(elapsed*1000,3) if entry['phase']=='waiting' else None
    _emit(level, outcome, entry, elapsed_ms=round(elapsed*1000, 3), wait_ms=wait_ms,
          hold_ms=round(hold*1000, 3) if hold is not None and entry['wait_ms'] is not None else None,
          observed_hold_ms=round(hold*1000,3) if hold is not None and entry['wait_ms'] is None else None,
          sqlite_code=getattr(error, 'sqlite_errorcode', None), sqlite_name=getattr(error, 'sqlite_errorname', None))


def _error(connection, outcome, error):
    entry = connection._transaction_entry
    if entry is not None and entry['acquired'] is not None and connection.in_transaction:
        # A failed statement/COMMIT does not necessarily release the write lock.
        _emit(logging.WARNING, outcome, entry, sqlite_code=getattr(error,'sqlite_errorcode',None),
              sqlite_name=getattr(error,'sqlite_errorname',None))
    else:
        _finish(connection,outcome,error)


class ObservedCursor(sqlite3.Cursor):
    def execute(self, sql, parameters=()):
        return self.connection._statement(sql, lambda: super(ObservedCursor, self).execute(sql, parameters))

    def executemany(self, sql, parameters):
        return self.connection._statement(sql, lambda: super(ObservedCursor, self).executemany(sql, parameters))

    def executescript(self, sql):
        self.connection.commit()  # Same implicit-commit behavior as sqlite3.executescript.
        _start(self.connection, 'script')
        try:
            result = super().executescript(sql)
        except BaseException as error:
            _error(self.connection, 'error', error)
            raise
        if self.connection.in_transaction:
            _acquired(self.connection)
        else:
            _finish(self.connection, 'script_finished')
        return result


class ObservedConnection(sqlite3.Connection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._transaction_id = uuid.uuid4().hex[:12]
        self._transaction_entry = None

    def cursor(self, factory=ObservedCursor):
        return super().cursor(factory)

    def execute(self, sql, parameters=()):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, parameters):
        return self.cursor().executemany(sql, parameters)

    def executescript(self, sql):
        return self.cursor().executescript(sql)

    def _statement(self, sql, execute):
        words = sql.lstrip().split(None, 2)
        command = words[0].upper().rstrip(';') if words else ''
        immediate = command == 'BEGIN' and len(words)>1 and words[1].upper().rstrip(';') in ('IMMEDIATE','EXCLUSIVE')
        writing = command in {'INSERT','REPLACE','UPDATE','DELETE','CREATE','DROP','ALTER','REINDEX','VACUUM'}
        if immediate or writing:
            _start(self, 'waiting' if immediate else 'write_statement')
        try:
            result = execute()
        except BaseException as error:
            _error(self, 'error', error)
            raise
        if immediate or writing:
            if self.in_transaction:
                _acquired(self, measured_wait=immediate)
            else:
                _finish(self, 'autocommit')
        elif command in {'COMMIT','END','ROLLBACK'} and not self.in_transaction:
            _finish(self, 'rollback' if command == 'ROLLBACK' else 'commit')
        elif command == 'RELEASE' and not self.in_transaction:
            _finish(self, 'commit')
        return result

    def commit(self):
        try:
            super().commit()
        except BaseException as error:
            _error(self, 'commit_error', error)
            raise
        _finish(self, 'commit')

    def rollback(self):
        try:
            super().rollback()
        finally:
            _finish(self, 'rollback')

    def close(self):
        try:
            super().close()
        finally:
            _finish(self, 'closed_rollback')

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            try:
                self.commit()
            except BaseException:
                self.rollback()
                raise
        else:
            self.rollback()
        return False

    def __del__(self):
        try:
            if getattr(self, '_transaction_entry', None) is not None:
                _finish(self, 'released')
        except Exception:
            pass


class TransactionCancelled(Exception):
    pass


def write_transaction(db, name, callback, *, job_id=None, stop=None, attempts=5):
    """Retry an entire short atomic callback; it must have no external side effects.

    Never retry a statement inside a stale read snapshot. Callers finish their
    read snapshot first and validate revisions again inside callback.
    """
    if db.in_transaction:
        raise RuntimeError('Finish the read transaction before publishing writes.')
    timeout = db.execute('PRAGMA busy_timeout').fetchone()[0]
    with operation(name, job_id):
        try:
            db.execute('PRAGMA busy_timeout=250')
            for attempt in range(attempts):
                if stop is not None and stop.is_set():
                    raise TransactionCancelled()
                try:
                    db.execute('BEGIN IMMEDIATE')
                    result = callback(db)
                    if stop is not None and stop.is_set():
                        raise TransactionCancelled()
                    db.commit()
                    return result
                except BaseException as error:
                    db.rollback()
                    if not is_busy(error) or attempt+1 == attempts:
                        raise
                    delay = min(.05*2**attempt, 1) + random.uniform(0, .025)
                    LOG.warning('transaction retry operation=%s job=%s pid=%s thread=%s attempt=%s sqlite_code=%s sqlite_name=%s',
                                _tag(name), _tag(job_id) if job_id is not None else None, os.getpid(),
                                threading.current_thread().name, attempt+1,
                                getattr(error,'sqlite_errorcode',None),getattr(error,'sqlite_errorname',None))
                    if stop is not None:
                        if stop.wait(delay):raise TransactionCancelled()
                    else:
                        time.sleep(delay)
        finally:
            db.execute(f'PRAGMA busy_timeout={int(timeout)}')
