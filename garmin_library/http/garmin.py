"""Same-origin UI controls for an explicitly requested Garmin fetch."""
import logging
import sqlite3

from garmin_library.errors import AppError
from garmin_library.garmin_sync import fetch_status, request_fetch

LOG=logging.getLogger(__name__)


def handle(handler,method):
    try:
        if method=='GET':return handler.send_json(fetch_status(handler.context))
        if method!='POST':raise AppError(405,'Method not allowed.')
        handler.mutation_payload()
        return handler.send_json(request_fetch(handler.context),202)
    except AppError as error:
        handler.send_json({'error':error.message},error.status)
    except sqlite3.OperationalError:
        handler.send_json({'error':'The activity database is busy. Please retry shortly.'},503)
    except Exception:
        LOG.exception('Garmin fetch control request failed')
        handler.send_json({'error':'Could not read or start the Garmin fetch. Please retry.'},500)
