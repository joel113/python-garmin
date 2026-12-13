"""Paced Garmin Personal API requests and activity downloads."""
from __future__ import annotations

from pathlib import Path
from contextlib import closing
import io
import json
import logging
import os
import random
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import zipfile
import uuid

from garmin_library.activities import import_file
from garmin_library.workouts import fetch_activity_equipment, garmin_activity_id
from garmin_library.garmin_lock import fetch_lock, GarminFetchBusy

PERSONAL_API = "https://personal.connectapi.garmin.com"
API = PERSONAL_API

LOG = logging.getLogger(__name__)

class GarminFetchError(Exception):
    pass


class GarminFetchCancelled(Exception):
    pass


def pause(seconds,stop=None):
    if stop is not None:
        if stop.wait(seconds):raise GarminFetchCancelled()
    else:
        time.sleep(seconds)


def api_request(url: str, credential: str, method="GET", auth_scheme="Bearer", accept="*/*", retries=5,stop=None,on_retry=None):
    """Call Garmin with bounded retries for 429 and transient server errors."""
    headers = {"Authorization": f"{auth_scheme} {credential}", "Accept": accept}
    for attempt in range(retries + 1):
        if stop is not None and stop.is_set():raise GarminFetchCancelled()
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            retryable = exc.code == 429 or 500 <= exc.code < 600
            if not retryable or attempt == retries:
                raise
            retry_after = exc.headers.get("Retry-After")
            try:
                delay = min(float(retry_after), 300) if retry_after else min(2 ** attempt, 60)
            except ValueError:
                delay = min(2 ** attempt, 60)
            delay += random.uniform(0, min(1.0, delay * 0.1))
            LOG.warning("Garmin returned HTTP %s; retrying in %.1f seconds (%d/%d)", exc.code, delay, attempt + 1, retries)
            if on_retry is not None:on_retry(exc.code,delay)
            pause(delay,stop)


class GarminClient:
    """One token and one pacing clock for all requests in a CLI run."""

    def __init__(self, context, stop=None, on_retry=None):
        self.stop=stop
        self.on_retry=on_retry
        key = context.settings.api_key
        if not key:
            raise GarminFetchError('Set GARMIN_API_KEY in .env or your environment first.')
        try:
            token_data = api_request(PERSONAL_API + '/personalapitoken-service/personal-api/personal-api-key/token',
                                     key, 'POST', auth_scheme='ApiKey',stop=stop,on_retry=on_retry)
            self.token = token_data.decode('utf-8').strip()
        except (urllib.error.URLError, OSError, UnicodeError):
            raise GarminFetchError('Could not obtain a Garmin access token. Check your credentials and connection.') from None
        # Never include token responses or credentials in errors.
        if not self.token or self.token.count('.') != 2:
            raise GarminFetchError('Garmin returned an invalid access token.')
        self.last_request_at = time.monotonic()

    def get(self, path, accept='*/*'):
        wait = 1.0 - (time.monotonic() - self.last_request_at)
        if wait > 0:
            pause(wait,getattr(self,'stop',None))
        try:
            return api_request(API + path, self.token, accept=accept,stop=getattr(self,'stop',None),on_retry=getattr(self,'on_retry',None))
        finally:
            self.last_request_at = time.monotonic()


def fetch_new(context, progress=None, stop=None):
    try:
        with fetch_lock(context):
            result=_fetch_new(context,progress,stop)
    except GarminFetchBusy as error:
        raise GarminFetchError(str(error)) from None
    if progress is None:print(f"Downloaded and imported {result['downloaded']} new activities")
    return result


def _fetch_new(context, progress=None, stop=None):
    """Fetch while the caller owns fetch_lock; no HTTP/server dependencies."""
    counters={'scanned':0,'skipped':0,'downloaded':0,'failed':0,'warnings':0}
    def notify(phase,aid=None):
        if stop is not None and stop.is_set():raise GarminFetchCancelled()
        if progress is not None:progress({**counters,'phase':phase,'activity_id':aid})
    def retry(code,delay):
        notify(f'Garmin HTTP {code}; retrying in {delay:.0f} seconds')
    notify('Authenticating with Garmin')
    client=GarminClient(context,stop=stop,on_retry=retry if progress is not None else None)
    context.settings.activities_path.mkdir(parents=True,exist_ok=True)
    with closing(context.connect()) as db:
        known={row[0] for row in db.execute('SELECT id FROM activities')}
    start=0
    while True:
        notify('Checking Garmin activities')
        try:
            items=json.loads(client.get(f'/activitylist-service/activities/search/activities?start={start}&limit=100'))
        except urllib.error.HTTPError as error:
            raise GarminFetchError(f'Garmin activity listing failed (HTTP {error.code}). Already imported activities are preserved.') from None
        except (urllib.error.URLError,OSError,ValueError,UnicodeError):
            raise GarminFetchError('Could not read the Garmin activity list. Already imported activities are preserved.') from None
        if not isinstance(items,list):raise GarminFetchError('Garmin returned an invalid activity list.')
        if not items:break
        for item in items:
            if stop is not None and stop.is_set():raise GarminFetchCancelled()
            counters['scanned']+=1
            aid=str(item.get('activityId','')) if isinstance(item,dict) else ''
            if not garmin_activity_id(aid) or aid in known:
                counters['skipped']+=1
                continue
            try:
                target=next((context.settings.activities_path/(aid+suffix) for suffix in ('.fit','.gpx')
                             if (context.settings.activities_path/(aid+suffix)).is_file()),None)
                if target is None:
                    notify('Downloading activity',aid)
                    data=client.get(f'/download-service/files/activity/{aid}',
                                    accept='application/zip, application/x-zip-compressed, application/octet-stream')
                    with zipfile.ZipFile(io.BytesIO(data)) as archive:
                        file_name=next((name for suffix in ('.fit','.gpx') for name in archive.namelist() if name.lower().endswith(suffix)),None)
                        if file_name is None:
                            counters['failed']+=1
                            LOG.warning('No FIT or GPX file in download for activity %s',aid)
                            continue
                        target=context.settings.activities_path/f'{aid}{Path(file_name).suffix.lower()}'
                        temporary=target.with_name('.'+target.name+'.'+uuid.uuid4().hex+'.part')
                        try:
                            temporary.write_bytes(archive.read(file_name))
                            # Atomic create preserves an original placed here by
                            # another importer while the download was running.
                            try:os.link(temporary,target)
                            except FileExistsError:pass
                        finally:
                            temporary.unlink(missing_ok=True)
                notify('Importing activity',aid)
                with closing(context.connect()) as db:
                    imported=import_file(db,target)
                if not imported:
                    counters['failed']+=1
                    continue
                counters['downloaded']+=1
                known.add(aid)
                notify('Fetching workout equipment',aid)
                try:
                    if not fetch_activity_equipment(context,client,aid):counters['warnings']+=1
                except SystemExit:
                    raise GarminFetchError('Garmin authentication failed while fetching workout equipment. Downloaded tracks are preserved.') from None
                except sqlite3.Error:
                    counters['warnings']+=1
                    LOG.warning('Activity %s imported; workout metadata could not be saved. Retry with fetch-equipment.',aid)
            except urllib.error.HTTPError as error:
                if error.code==401:raise GarminFetchError('Garmin authentication failed. Downloaded tracks are preserved.') from None
                counters['failed']+=1
                LOG.warning('Download failed for activity %s (HTTP %s)',aid,error.code)
            except (urllib.error.URLError,OSError,zipfile.BadZipFile):
                counters['failed']+=1
                LOG.warning('Download failed for activity %s; retry the fetch command.',aid)
            finally:
                notify('Checking Garmin activities')
        start+=len(items)
        if len(items)<100:break
    notify('Finished')
    return counters


def fetch_equipment(context, activity_id=None, refresh=False):
    try:
        with fetch_lock(context):
            _fetch_equipment(context, activity_id, refresh)
    except (GarminFetchError,GarminFetchBusy) as exc:
        sys.exit(str(exc))
    except sqlite3.OperationalError as exc:
        if 'locked' not in str(exc).lower() and 'busy' not in str(exc).lower():
            raise
        sys.exit('The activity database is busy with background work. Completed equipment downloads are saved; rerun fetch-equipment to resume.')


def _fetch_equipment(context, activity_id=None, refresh=False):
    with closing(context.connect()) as db:
        rows = db.execute('''SELECT a.id,w.fetched_at,w.last_error FROM activities a
            LEFT JOIN activity_workouts w ON w.activity_id=a.id
            WHERE (? IS NULL OR a.id=?) ORDER BY a.start_time DESC,a.id''', (activity_id, activity_id)).fetchall()
    if activity_id is not None and not rows:
        sys.exit('Activity not found in the local library.')
    skipped = sum(not garmin_activity_id(row['id']) for row in rows)
    ids = [row['id'] for row in rows if garmin_activity_id(row['id'])
           and (refresh or row['fetched_at'] is None or row['last_error'] is not None)]
    if not ids:
        print(f'No workout equipment needs fetching; {skipped} non-Garmin activity IDs skipped. Use --refresh to update completed results.')
        return
    client = GarminClient(context)
    completed = 0
    for index, aid in enumerate(ids, 1):
        LOG.info('Fetching workout equipment %d/%d for activity %s', index, len(ids), aid)
        completed += fetch_activity_equipment(context, client, aid)
    print(f'Workout equipment: {completed} fetched, {len(ids)-completed} failed, {skipped} non-Garmin activity IDs skipped.')
