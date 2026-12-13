"""Local sport corrections, preserving originals and invalidating affected caches."""
from contextlib import closing

from garmin_library.errors import AppError
from garmin_library.transactions import write_transaction

COMMON_SPORTS={'cycling','running','walking','hiking','swimming','ski_touring','cross_country_skating','training','other'}


def _row(db,aid):
    row=db.execute('''SELECT a.id,a.sport,e.source_sport,e.sport AS override_sport,
        COALESCE(e.revision,0) AS sport_revision,e.updated_at
        FROM activities a LEFT JOIN activity_sport_edits e ON e.activity_id=a.id WHERE a.id=?''',(aid,)).fetchone()
    if row is None:raise AppError(404,'Activity not found.')
    return {'id':row['id'],'sport':row['sport'],
            'source_sport':row['source_sport'] if row['sport_revision'] else row['sport'],
            'sport_edited':row['override_sport'] is not None,'sport_revision':row['sport_revision'],
            'updated_at':row['updated_at']}


def sport_choices(db):
    return sorted(COMMON_SPORTS|{row[0] for row in db.execute('SELECT sport FROM activities UNION SELECT source_sport FROM activity_sport_edits')
                                 if isinstance(row[0],str) and 0<len(row[0])<=80})


def activity_metadata(db,aid):
    return {**_row(db,aid),'sports':sport_choices(db)}


def edit_activity_sport(context,aid,payload):
    revision=payload.get('sport_revision')
    if isinstance(revision,bool) or not isinstance(revision,int) or revision<0:
        raise AppError(400,'Provide the activity sport revision.')
    reset=payload.get('reset',False)
    if not isinstance(reset,bool):raise AppError(400,'Reset must be true or false.')
    if reset and payload.get('sport') is not None:raise AppError(400,'Choose a new sport or reset to the file sport.')
    with closing(context.connect()) as db:
        choices=sport_choices(db)
        if not reset and (not isinstance(payload.get('sport'),str) or payload['sport'] not in choices):
            raise AppError(400,'Select a supported activity type.')
        def persist(connection):
            current=_row(connection,aid)
            if current['sport_revision']!=revision:
                raise AppError(409,'This activity was changed or reimported. Reload its details before saving.')
            new_sport=current['source_sport'] if reset else payload['sport']
            if (not reset and new_sport==current['sport']) or (reset and not current['sport_edited']):
                return current
            connection.execute('''INSERT INTO activity_sport_edits(activity_id,source_sport,sport,revision)
                VALUES(?,?,?,1) ON CONFLICT(activity_id) DO UPDATE SET sport=excluded.sport,
                revision=revision+1,updated_at=CURRENT_TIMESTAMP''',(aid,current['source_sport'],None if reset else new_sport))
            if new_sport!=current['sport']:
                # The existing activity-update trigger also queues destination
                # reclustering, preserving destination identities/custom names.
                connection.execute('UPDATE activities SET sport=? WHERE id=?',(new_sport,aid))
                connection.execute("UPDATE segments SET revision=revision+1,status='pending',error=NULL,progress_done=0,progress_total=0 WHERE sport IN (?,?)",(current['sport'],new_sport))
                # Sport changes affect Valhalla access/matching and speed buckets.
                # Revision changes cancel a worker using the old classification.
                connection.execute('''INSERT INTO network_source_versions(activity_id,revision) VALUES(?,1)
                    ON CONFLICT(activity_id) DO UPDATE SET revision=revision+1''',(aid,))
                source_revision=connection.execute('SELECT revision FROM network_source_versions WHERE activity_id=?',(aid,)).fetchone()[0]
                connection.execute('DELETE FROM network_contributions WHERE activity_id=?',(aid,))
                connection.execute("UPDATE network_jobs SET revision=?,status='cancelled',error=NULL WHERE activity_id=?",(source_revision,aid))
                if new_sport in ('cycling','running'):
                    connection.execute('''INSERT INTO network_jobs(generation,activity_id,revision)
                        SELECT id,?,? FROM network_generations WHERE status IN ('matching','published')
                        ON CONFLICT(generation,activity_id) DO UPDATE SET revision=excluded.revision,status='pending',
                        error=NULL,matched_points=0,unmatched_points=0,outside_coverage=0''',(aid,source_revision))
                connection.execute('''UPDATE network_state SET revision=revision+1,data_revision=data_revision+1,
                    status=CASE WHEN active_generation IS NOT NULL AND staging_generation IS NULL THEN 'processing' ELSE status END,
                    phase=CASE WHEN active_generation IS NOT NULL AND staging_generation IS NULL THEN 'matching activities' ELSE phase END WHERE id=1''')
                # Planned-route matching is across sports and geometry is unchanged:
                # retain its completed caches rather than queueing every route.
            return _row(connection,aid)
        result=write_transaction(db,'activities.edit_sport',persist,job_id=aid)
    return {**result,'sports':choices}
