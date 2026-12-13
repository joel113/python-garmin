# Garmin Activity Library

This project stores Garmin FIT and GPX activities locally, indexes activity metadata and GPS points in SQLite, and provides a searchable web map. It also keeps planned GPX routes in ordered collections with planning notes. Activity source files live in `storage/activities/`. Imported activity data can be recreated from them; saved segments, destination identities/custom names, and route notes/order require a database backup. Planned routes also require their original uploads beside the database.

## Setup

Install dependencies with [uv](https://docs.astral.sh/uv/):

```bash
uv sync
```

## Import existing FIT files

Import all `*.fit` and `*.gpx` files in `storage/activities/` into the configured database (by default `activities.sqlite3`):

```bash
uv run python app.py import
```

The import is safe to repeat. FIT files are keyed by their filename identifier and their metadata and track points are replaced on each import.

## Fetch new activities from Garmin

The Garmin Connect Personal API uses a Personal API key to obtain a short-lived bearer token. You can save your key in a `.env` file in the project root (already ignored by Git):

```dotenv
GARMIN_API_KEY=your-personal-api-key
```

The app reads `.env` automatically. A value already set in the shell takes precedence. Keep the key private and do not commit it. Then run:

```bash
uv run python app.py fetch
```

The fetch command saves supported FIT or GPX files to `storage/activities/` and imports newly downloaded files. GPX distance and duration are derived from its track points and timestamps. Garmin API key and token details are documented in the [Personal API guide](https://developer.garmin.com/gc-developer-program/personal/personal-api/) and [FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq/).

In the web app, **Tracks → Fetch from Garmin** starts the same download/import flow in a background worker. It displays the current phase, checked/skipped activities, new imports, failures, and workout-metadata warnings, including Garmin retry waits. The activity list, summary, and sport filters refresh when the job finishes, including after a partial failure. Segment, route, and street/path matching continue independently after import.

The button uses `GARMIN_API_KEY` already configured on the server; credentials are never entered or returned in the browser. Without that setting, the button explains how to configure it. The web server must be recreated after changing its environment. A same-origin `POST /api/garmin/fetch` with `{}` explicitly queues a job; `GET /api/garmin/fetch` reads local progress without contacting Garmin. Merely opening the app never starts a download.

Only one Garmin fetch can run per library. UI requests reject duplicate queued/running jobs, and an advisory lock adjacent to SQLite prevents overlap with `fetch` and `fetch-equipment` CLI commands using the same database on macOS/Linux. A UI job waits while a CLI fetch owns that lock. Progress survives browser refreshes; a process/container restart marks an unfinished running job interrupted, preserving committed imports and source files. Click the button again to resume by skipping known activities. A queued request that has not started remains queued. Existing source files can be imported after an earlier failed import without downloading or overwriting them.

Newly fetched activities also download their structured workout instructions and step equipment through Garmin's activity-workouts endpoint. **Tracks → Track details → Workout equipment** shows equipment categories, such as swim fins or kickboards, with their workout and step names. These are workout instructions, not proof of actual use or assignments of specific bikes/shoes from Garmin Gear. Track details read the local database and never request Garmin data themselves.

Backfill equipment for already imported activities, or refresh previously fetched results:

```bash
uv run python app.py fetch-equipment
uv run python app.py fetch-equipment --activity-id 123456789 --refresh
uv run python app.py fetch-equipment --refresh
```

For the container's mounted library, use `podman compose run --rm app fetch-equipment` (or `docker compose run --rm app fetch-equipment`); the same options are supported. Use the same database configuration as your web server. These commands require `GARMIN_API_KEY` from `.env` or the environment.

Backfill saves progress after every activity and normally skips successful results, including activities with no workouts or no specified equipment. Rerunning resumes missing/failed requests without re-downloading FIT/GPX files. `--refresh` also updates successful results; `--activity-id` limits the run to one local activity. Non-numeric local IDs are skipped. Requests are paced and retain bounded backoff for rate limits and transient errors. Authentication failure stops the run; individual failures are recorded without clearing older successful data. FIT/GPX reimports preserve this metadata. Equipment fetching does not invalidate geometry matching.

The read-only `GET /api/track/{id}/equipment` endpoint exposes fetch status, timestamps, sanitized errors, distinct equipment types (excluding `NONE`), and ordered workout/step data. Unknown equipment identifiers remain available. Database backups include workout equipment; original FIT/GPX files alone cannot reconstruct it without another Garmin request.

## Start the web application

```bash
uv run python app.py serve
```

Open <http://127.0.0.1:8000>. Use the left navigation to switch between Summary, Heatmap, Tracks, Segments, Destinations, and Routes. The summary shows totals, GPS coverage, sports, and recent activities. The heatmap draws all activity tracks on a map with a sport filter; overlapping paths show frequently visited routes. Coordinates are sampled for responsiveness. Tracks shows an activity list alongside its map and identifies activities without GPS. Routes holds planned journeys and their collection order. To choose another port, for example `9000`:

```bash
uv run python app.py serve --port 9000
```

The map uses Leaflet and OpenStreetMap tiles and therefore needs an internet connection to display the base map. The application server listens on localhost.

To change the database location, set `GARMIN_DB_PATH` in `.env` or the environment. Relative paths are resolved from the project root and missing parent directories are created automatically. The default remains `activities.sqlite3` in the project root. `serve --host` changes the listening address; its default remains `127.0.0.1`.

In Summary, **Compare periods** lets you choose two years, months, or weeks and optionally filter by sport. It compares activity count, distance, and recorded time with bars, absolute changes, and percentage changes relative to period B. Weeks use ISO week numbers and run Monday–Sunday. Periods without activities show zero; missing dates are excluded. Ongoing periods and partially imported history may be incomplete.

Tracks includes an activity details panel with its matched segments and traversal times. Checkpoints and traversed portions are drawn above the main track with contrasting outlines, permanent name labels, and start/finish markers. Use **Show segments on map** to toggle them, or select a segment/pass in the details panel to zoom to it. Gold, silver, and bronze medals mark ranks 1, 2, and 3. Rankings compare each activity's best timed pass on that segment; repeated laps cannot occupy multiple podium places. Times tied to the nearest millisecond share a rank (competition ranking, such as 1, 1, 3). Single-point visits and untimed passes receive no medals. Pending matches refresh automatically while viewing the track.

In the heatmap, choose **Overlapping routes** for the density view or **Individual tracks** for more visible routes that highlight on hover. Click a route to open its full track in Tracks. The route color picker updates either heatmap mode immediately.

The Tracks activity list also shows gold, silver, and bronze medal icons for podium finishes on saved segments. Each badge puts the count before the icon (for example, `2 x` followed by a gold medal for two first-place segments); hover for the segment names. The abstract medal artwork also appears in track details and as compact 26 × 30 px map markers.

Enable **Color track by speed** in Tracks to color the route from blue (slow) through cyan, green, and yellow to red (fast). A legend shows the scale for the selected track, using its 95th-percentile speed as the red threshold so occasional GPS spikes do not dominate the colors. Hover over a colored section for its estimated speed range. Speeds are calculated from stored GPS coordinates and timestamps, so no reimport is needed. Missing/non-increasing timestamps, intervals over five minutes, and implausible speeds above 198 km/h appear gray. Existing GPS discontinuities remain disconnected, and segment overlays remain above the speed colors. Turn the option off to restore the plain route without changing the map view.

Enable **Color track by temperature** for blue-to-red coloring from the selected track's coldest to warmest recorded sensor readings, with a °C legend. Speed and temperature coloring are mutually exclusive; segment overlays remain independent. FIT record temperatures and Garmin GPX `atemp` extensions are supported. Each line section uses the mean of its available endpoint readings; sections with no readings are gray. Constant temperatures use a single color. Tracks with no usable temperature data retain the plain route with an unavailable message.

Temperature is stored in the database for new imports. For existing tracks, the first temperature request reads and caches the source FIT/GPX file without reimporting the activity or changing segment/destination identities. Source coordinates are checked against the stored track before readings are attached. No weather service or inferred outdoor temperature is used.

The heatmap uses an approximate budget of 800,000 coordinates across the selected sports, with reduced map simplification to preserve curves when zooming in. Larger selections can take longer to load; the Tracks view uses all stored coordinates.

Both map views split routes at GPS discontinuities before sampling. Connections are omitted when timestamps go backwards, a gap exceeds five minutes with more than 500 m of displacement, or a jump exceeds 300 m at over 55 m/s (198 km/h). Without timestamps, jumps over 10 km are split. Isolated points are omitted from the display. Source files and database records are preserved; this is a display heuristic, and unusually fast activities or long GPS gaps may be split too.

## Segments

Open **Segments** in the left navigation and choose **New segment**. Enter a name, choose an existing sport, and click the map to place numbered checkpoints. Drag markers to move them, remove checkpoints from the list, or undo checkpoint changes. Save to start automatic matching. You can edit or delete saved segments from their detail view.

A single checkpoint counts visits. Two or more checkpoints match forward traversals through every checkpoint in order and rank elapsed time from the first checkpoint's entry to the last. A checkpoint is a circle with an editable tolerance of 5–500 metres (30 m by default). Tracks may cross circles between recorded points: crossing times are interpolated. Leaving 1.5 times the radius rearms a checkpoint, avoiding repeated visits from GPS jitter. Repeated laps count separately. Missing timestamps produce untimed traversals; stops are included in elapsed time. GPS discontinuities split matching, just as in the map views.

Matching uses exact sport values: cycling segments match cycling activities, and GPX tracks with unknown sport match only segments assigned to `gpx`. Results show traversal and activity counts, the fastest timed pass, matching activity routes, and a paginated traversal list. Select a traversal to highlight it, or open the full activity. Checkpoints do not require following the straight line between them.

Matching runs in a background worker while the app server is running; the first startup builds bounding boxes for existing activities. Imports made offline queue work for the next server start. Imports and edits invalidate affected results; the UI displays progress and automatically refreshes. Run only one application server per database so it owns the matching worker.

**Back up your database: segment definitions cannot be recreated from FIT/GPX files.** Use SQLite's backup API to include committed WAL data safely, even while the app is running. This example backs up the default project-root database; for a migrated Docker database, use the container backup command below.

```bash
uv run python -c 'import sqlite3; source=sqlite3.connect("activities.sqlite3"); target=sqlite3.connect("activities-backup.sqlite3"); source.backup(target); target.close(); source.close()'
```

To restore, stop the application, use SQLite's backup API from the backup file into the destination database, and restart the app. Keep backups private and outside Git.

## Destinations

Open **Destinations** to discover frequently visited places from trip start and end locations. The map and ranked list use distinct trips: a round trip counts once toward popularity but adds both a departure and an arrival. Select a place to see its centroid, member endpoints, and paginated trip list. Clicking a trip or endpoint opens Tracks. Green dots indicate departures and orange dots indicate arrivals.

Clustering uses scikit-learn DBSCAN with haversine distance on coordinates in radians. The defaults are a **75 m neighborhood distance** and **three distinct trips**. DBSCAN uses three endpoint samples as its density minimum, followed by a distinct-trip check; isolated stops and clusters with too few trips remain unassigned. Exact duplicate coordinates use sample weights to reduce memory without changing density semantics. Neighbor chains can connect areas larger than the configured distance.

Under **Clustering settings**, adjust the neighborhood distance (10–1000 m) and minimum distinct trips (2–100), then choose **Recluster destinations**. All sports, including GPX, contribute to shared places. The sport filter changes displayed counts and associated trips without changing the clusters or their identities.

First startup prepares endpoints from existing activities in the background. Endpoint extraction ignores pre-activity timestamps, invalid coordinates, isolated GPS points, and existing GPS discontinuities. Trips without a usable continuous track are excluded. Imports, replacements, and deletions automatically queue processing after a short quiet period. The UI shows progress, preserves previous results while updating, and refreshes automatically. If processing fails, use Recluster destinations to retry. Processing requires the app server to be running.

New places receive a coordinate-based ID such as `dest_48.1672_11.5354`, rounded to four decimal places (about 11 m of latitude). The full-precision spherical centroid is stored separately and can move while the ID stays fixed. Updates match old and new clusters by shared endpoints first and proximity second. The largest matching child retains an ID after a split; a merge retains the strongest overlapping identity. Coordinate collisions receive a deterministic suffix. Retired IDs are not recycled.

You can save an optional custom name such as Home or Office. Clearing the name returns to displaying the geographic ID. Names survive normal reclustering. Retired destinations and names remain in the database but do not appear in the active list. Back up the SQLite database to preserve names and identity history; source FIT/GPX files alone cannot reconstruct them. No reverse-geocoding service or Garmin request is used for destination discovery.

## Planned Routes

Open **Routes** to keep planned journeys separate from completed activities. Choose **Upload GPX** to upload one or several files. Each file can be up to 25 MiB and contain up to 200,000 points, including waypoints. GPX 1.0/1.1 tracks and routes are supported without timestamps; waypoint-only files are rejected. Track segments stay separate, and waypoints are shown as annotations rather than joined into the route line.

Create a named **collection** for a trip or cycling holiday. Uploading while a collection is selected appends routes to its order. Drag routes into position, or use the up/down arrows. Each collection has its own saved order and numbered map markers. **All routes** is the library rather than a manually ordered collection.

A route can belong to several collections. Select it in All routes and use **Add to collection** in its details to reuse it. Its name, sport, and planning notes are shared across those collections; the position is independent in each. Uploading an identical GPX reuses the existing route without replacing its metadata or notes.

The map shows the collection together and highlights the selected route. Use **Show collection routes**, **Fit collection**, or **Zoom to route** to choose the view. Large collection previews may be simplified, while selecting a route loads its full geometry. Downloads always retain every original point and extension.

Edit the selected route's name, sport, and plain-text notes, then choose **Save route**. Downloads include **Download original GPX** and **Download notes** as a separate text file. The GPX bytes remain exactly as uploaded, so renaming a route or editing notes does not change the original file's internal name or metadata. Distance is calculated within each track part; elevation gain is shown when available, with a partial-coverage label when needed.

**Remove** removes one collection membership. **Delete route from library** removes the route, its notes, its original upload, and every membership after confirmation. Deleting a collection preserves all routes and notes. Concurrent collection changes are detected; refresh the collection and retry a stale reorder.

Original uploads live in a `routes/` directory beside the configured database: normally `routes/` in the project root, or `storage/routes/` when using the container setup. The existing `storage/` mount already persists them. Back up **both the database and this directory** to preserve planned routes, notes, and collection order. For a consistent joint backup, stop the app before backing up the database with SQLite's backup API and copying its routes directory.

For Komoot, export a planned route as GPX and upload that file here. Download a GPX to import it as a **course** in Garmin Connect using [Garmin's course-import instructions](https://support.garmin.com/en-US/?faq=wKuZXCaZRP4mWPX5aRz5h5). This version does not connect directly to Komoot accounts or publish through Garmin APIs; the existing Garmin Personal API key is for pulling data. Planned routes do not affect activity statistics, segments, or destination discovery.

## Route matching

Tracks and Routes show **Full** and **Partial** matches between recorded activities and planned routes. Both views show the percentage of the planned route completed, the percentage of the recorded track shared, shared distance, and forward/reverse direction. A 100 km track that follows an entire 20 km planned route can be a full match, with about 20% track coverage. All sports are compared.

The defaults are **50 m GPS tolerance**, **Full at 90% route coverage OR 20 km shared**, and **Partial at 20% OR 5 km shared**. Full is checked first. For example, following 5 km of a 500 km route qualifies as Partial even though coverage is only 1%; following 20 km qualifies as Full with these settings. The Full label therefore indicates that a Full threshold was reached, rather than necessarily completing the entire route. Both coverage percentages remain visible.

Under **Route matching settings** in Routes, adjust tolerance (10–200 m), percentages, and shared-distance thresholds, then choose **Save and recalculate**. Blank kilometre fields disable their distance criterion; enabled distances must be positive, and Partial must be below Full when both are enabled. Percentage thresholds retain `0 < Partial < Full ≤ 100`. Settings are shared globally. The existing minimum overlap of **250 m**, or half the route length for routes shorter than 500 m, still applies to exclude incidental crossings. **Reload settings** resolves conflicting edits. Existing databases are safely upgraded, preserving percentage settings and queuing recalculation to discover overlaps that were previously excluded.

Select a match in the details list. Enable **Show route match on map** in Tracks, or **Show track match on map** in Routes, to display the selected counterpart as a purple dashed line with matched portions highlighted in green (Full) or amber (Partial). Both toggles start off. **Zoom to match** changes the map bounds; selecting or toggling a match preserves zoom. Use **Open route/track** to navigate to the counterpart. Lists are paginated and sorted by match classification, route coverage, then shared distance. Segment overlays and speed/temperature coloring remain independently controlled.

Matching samples continuous paths at intervals of at most 20 m and uses spatial radius searches followed by distance-weighted ordered alignment. It evaluates forward and reverse separately, supports closed loops starting at a different point, and counts each planned-route portion only once. Detours and missing portions do not contribute coverage. Separate GPX parts and existing GPS discontinuities are never joined by artificial lines. Coverage is an estimate: GPS tolerance can include nearby parallel paths, and very short routes are less distinctive. Original FIT/GPX files and stored activity points remain unchanged.

A background worker runs with the single app server. **Uploading a new route queues only that route**, comparing it with recorded activities. Identical uploads reuse the existing route and do not queue matching. Each route publishes its results separately; uploading another route does not cancel work already in progress or invalidate completed routes. SQLite persists the per-route queue, including routes with no matches, so restarts resume unfinished work rather than recalculating completed routes. Deleting a route removes its job and cached matches without reprocessing other routes.

Activity imports/replacements/deletions, matching settings changes, and **Retry matching** queue all routes. Editing route notes, names, sports, or collection order does not. Job revisions prevent outdated work from publishing after an activity or settings change. Previous results remain listed while an affected route updates; unaffected routes retain usable map geometry. Failures are isolated to their route, allowing other jobs to finish. Views refresh automatically and failed jobs offer Retry matching. On upgrade, completed legacy caches are retained; an unfinished legacy global calculation is queued once because it has no per-route completion records. Back up the database to preserve matching settings and queue state; cached matches can be recalculated.

Synthetic algorithm and SQLite lifecycle scenarios are provided in `tests/test_route_matching.py`. The backend refactor also includes configuration, CLI/import/export, HTTP compatibility/security, mocked Garmin, and worker lifecycle tests. Additional acceptance scenarios for an explicitly authorized verification session are: concurrent imports/settings changes must prevent stale publication; restarting during processing must resume work; both views must show identical metrics; pagination, counterpart navigation, unsaved route edits, map toggles/zoom, and simultaneous segment/speed/temperature overlays must work together. Verify source files, segment definitions, destination identities, and route notes remain intact after recalculation.

## Correct an activity type

Track details have a persistent date/sport/distance/duration header and four tabs: **Overview**, **Segments**, **Route matches**, and **Equipment**. Overview contains exploration statistics and a collapsible activity-type editor; longer exploration explanations are under **Coverage details**. Each tab scrolls within the details area, and the layout stacks on small screens.

Open a recorded track and use the **Edit activity** shortcut in the details header, or expand **Overview → Activity type**. Choose its **Activity type** (for example, change cycling to running) and select **Save activity**. The activity list, summary, and sport filters refresh with the corrected classification. **Reset to file type** restores the activity type from its imported source.

Ski touring (`ski_touring`) and Cross-country skating (`cross_country_skating`) are available in the activity-type editor. After assigning either to a track, it appears in the Summary, Heatmap, Segments, and Destinations sport selectors, alongside other recorded sports.

Corrections are local to this library: the original FIT/GPX and the Garmin Connect activity remain unchanged. The SQLite database stores the correction separately, preserving it through FIT/GPX reimports and tracking the latest type read from the source file. Back up SQLite to preserve corrections. Concurrent or stale edits return a conflict instead of overwriting a newer correction.

Changes queue matching for segments of the old/new sports, refresh destinations, remove stale street/path contributions, and queue fresh coverage matches when the corrected sport is cycling or running. Other sports leave no cycling/running contribution. Existing map graphs, GPS points, temperatures, and workout metadata are preserved. Planned-route matching remains cached because it compares geometry across sports; an activity-type correction does not change that geometry. No Garmin requests or regional map downloads are made by saving an edit.

The local editing API is `GET /api/track/{id}/metadata` and same-origin `PUT /api/track/{id}/metadata`. A save sends `{"sport":"running","sport_revision":0}` using the current revision returned by GET; reset sends `{"reset":true,"sport_revision":1}`. The metadata response includes the effective/file sports, available choices, correction flag, and revision. The existing track-geometry response is unchanged.

## Street/path coverage heatmap

### Newly explored paths per activity

**Tracks → Track details → New paths** estimates the kilometres first recorded in your library, compared with strictly earlier cycling and running activities across both sports and either direction. The percentage uses **unique matched path distance**, not the recorded activity distance: laps and return journeys count once. A partially familiar street section contributes only its newly covered portion. Equal activity start times do not count as earlier history. Timestamps without an offset are interpreted as UTC.

Enable **Highlight new paths** to draw newly explored portions on the matched street/path geometry in magenta with a white outline. This option starts off and works independently of speed/temperature colors, route matches, and segment overlays. It preserves the map zoom. Use **Refresh exploration** after background matching completes or history changes.

The feature uses existing published map matches for both historical and newly imported activities; it does not fetch Garmin data, build maps, or rematch tracks. Estimates are calculated on demand from a consistent database snapshot, so importing or deleting older activities and replacing published maps updates the comparison. Incomplete earlier matches or missing history dates make an estimate provisional. Unmatched GPS samples and paths outside installed coverage are unknown, not automatically new. A missing activity date, unsupported sport, pending/failed match, or zero matched distance is shown explicitly rather than as a zero-percent result.

`GET /api/track/{id}/exploration` returns availability, estimated `new_m`, `matched_unique_m`, `new_percent`, and history/coverage completeness. Add `?geometry=1` for newly explored portions as a GeoJSON FeatureCollection. The additive contribution index supports lookups by generation and section without scanning the full network. Installing the updated schema may require a database write lock while that index is created; original data and completed matches remain intact.

### Heatmap setup

Choose **Heatmap → Street/path coverage** for a unified view of recorded cycling and running on OpenStreetMap streets and paths. The existing Overlapping routes and Individual tracks modes remain available. This feature starts **unconfigured**: it does not download regional maps or send historical tracks anywhere on startup.

Expand **Street/path map setup** and use **Around my tracks** (the default). Set the buffer on each side of your tracks, normally **2 km**, then choose **Preview track-based coverage**. The app scans usable cycling/running tracks locally, ignores pre-activity timestamps and GPS discontinuities, and creates separate corridors around scattered trips. It does not fill the enormous bounding rectangle between distant rides. Preview shows the area, number of activities, automatically chosen smaller Geofabrik extracts, total download size, and a minimum temporary source-workspace estimate. **Fit preview** shows the proposed area on the map. Preview fetches metadata only; it downloads no OSM extracts and uploads no GPS traces.

Choose **Build cropped coverage** to proceed. Sources are downloaded **one at a time**, cropped to the track corridor plus a 1 km routing margin, and removed as soon as each crop succeeds. The graph is built from the compact crops, and SQLite imports only the requested display corridor. The routing margin and complete-way extraction preserve connectivity without marking streets outside the requested area as covered. A positive buffer from 0.25 to 20 km is supported. Partial crop manifests let interrupted builds reuse completed crops. Existing coverage remains available during rebuilding.

The source-workspace estimate is based on 2.5 times the largest proposed extract plus 512 MiB, rather than six times a DACH-wide download. Additional graph-build space is checked against the **actual cropped size**. These are minimum safety checks, not exact final-size promises: a source extract still has to be downloaded before it can be cropped. Preview cannot guarantee a tiny download where the provider offers only a large extract. After building, the status reports cropped input size and retained routing-file size; coverage rows and statistics additionally occupy SQLite.

**Whole selected regions** remains available for deliberate full-region coverage. In that mode select all desired named regions and review the larger download/workspace requirements. Cancel a previously staged DACH/full-region setup before starting the smaller track-based build. Cancel stops its engine subprocess, while preserving the currently published graph. Retry resumes failed work. New tracks outside an installed corridor are reported as needing expansion; preview and Build again to include them. Expansion never automatically starts large downloads.

The map uses these encodings:

- **Cycling / Running:** blue-to-red median recorded speed for each short network section. The red reference is the published sport's 95th percentile, so occasional fast sections do not dominate the scale.
- **Line width:** logarithmic frequency by distinct activity, from 2 to 10 pixels. Repeated laps or opposite-direction passes in the same activity count once, while their distance and recorded elapsed time contribute to that activity's speed.
- **All included sports:** cycling plus running frequency in a neutral color; their speed distributions are not pooled.
- **Thin gray:** no qualifying recorded coverage for the selected sport. Purple visited sections have no usable recorded speed. Outside installed regions means unknown coverage, not unvisited.

Hover for the street/path name, activity count, typical speed, and speed sample count. Click a section for a paginated activity list and links to Tracks. Turn off **Show unvisited paths** to show recorded coverage alone. Low-zoom tiles are simplified; gray paths appear from zoom 12, and zoom 15+ provides local street/path detail. Network sections are approximately 25 m and preserve partially traversed intervals, so following part of a long OSM way does not mark the whole way visited.

Speed comes from original GPS timestamps projected onto the matched path, never Valhalla's estimated road speeds. Each activity contributes its aggregate elapsed speed on a section, including continuously recorded stops, and the displayed typical value is the median across activities. Missing/non-increasing timestamps, intervals longer than five minutes, and implausible speeds do not contribute speed samples; usable geometry can still contribute frequency. Unmatched, low-confidence, off-network, and discontinuous portions are not connected artificially. Initial scope is exact `cycling` and `running` sport values; unknown-sport GPX and other sports are counted as excluded. Planned Routes never contribute.

Compose runs a separate **network-engine** service using pinned Valhalla 3.6.3. It is reachable only on the internal Compose network, mounts only `storage/network/`, and does not receive Garmin credentials or the personal SQLite database. Matching requests remain local. Regional PBF downloads come from Geofabrik; existing map tiles and browser assets still use their normal internet providers. Network data retains OpenStreetMap attribution.

The graph and displayed network are built from the same merged OSM snapshot. Overlapping extracts are deduplicated and resolved to their latest object versions. SQLite stores short network sections, spatial bounds, per-activity contributions, aggregates, source revisions, and durable jobs. Data under `storage/network/sources/` and `storage/network/generations/` stores downloaded extracts, checksums, routing tiles, logs, and manifests. Keep this directory with SQLite when preserving the built layer; derived coverage can also be rebuilt from original activity files and regional downloads. Builds do not modify original FIT/GPX files, saved segments, destination identities, or planned routes.

New/replaced activities queue only their own matching jobs; deletion removes their contributions and recalculates affected section aggregates. A single server worker retries transient service errors, resumes interrupted work, and prevents stale jobs from publishing. Region or corridor changes build and match a staging graph; the previous published graph remains visible until the new generation and its aggregates are ready. Requests pin their graph generation so old and new tiles cannot mix. Failed activities are reported and can be retried before a staged graph is published. Full source downloads, merged PBFs, and compact crop intermediates are removed after they are no longer needed. Active/staging routing graphs are always protected. Superseded or cancelled generations are pruned after a 10-minute grace period, including their derived SQLite rows; the cleanup worker retries when the engine is busy. Only generation-owned map artifacts are removed, never FIT/GPX originals or user definitions. Freed SQLite pages are reused by later builds; deleting derived rows does not necessarily shrink an already-large SQLite file on disk.

For direct `uv` use, `GARMIN_NETWORK_ENGINE_URL` defaults to `http://127.0.0.1:8002`. Run the engine image with a localhost-published port and mount the configured database's adjacent `network/` directory at `/network`. The standard Compose setup sets `http://network-engine:8002` internally and needs no host-published engine port.

An explicitly authorized, repeatable integration check is available using **only synthetic OSM and GPS fixtures**. Mount a scratch directory as `/network` in a dedicated engine container on localhost port 18002, then run:

```bash
uv run python tests/network_smoke.py --shared-root /path/to/the/scratch-directory --engine-url http://127.0.0.1:18002 --track-crop
```

This crops a tiny artificial street grid to a local corridor, matches noisy cycling and reverse running traces, publishes a temporary database, decodes visited/unvisited vector tiles, and confirms matching still works after intermediate cleanup. It performs no Garmin fetch and downloads no regional extracts. Stop the dedicated test container before removing its scratch directory.

## Run with Docker Compose

Install Docker with Compose support (for example Docker Desktop), then use the commands below from the project root. The container runs Python 3.12 with dependencies installed from `uv.lock` during the build; it does not install packages at startup.

### Prepare host folders and configuration

Persistent container data uses this layout:

```text
storage/
├── activities.sqlite3
├── activities/         # Original FIT/GPX activities
├── routes/             # Original planned GPX routes
├── network/            # Downloaded regional OSM data, routing graphs, and manifests
└── backups/            # Dated database backups
```

If upgrading from the old root-level `activities/` folder, follow **Move an existing activity directory once** below before creating the destination directory.

```bash
mkdir -p storage/activities storage/network analysis
id -u
id -g
```

Set `LOCAL_UID` and `LOCAL_GID` in your existing `.env` to those two numbers so the non-root container can write to your host folders. See `.env.example` for all settings; copy it only if you do not already have a `.env`.

```dotenv
APP_PORT=8001
LOCAL_UID=1000
LOCAL_GID=1000
```

Use your actual user/group numbers (macOS commonly differs from 1000). Existing files must be readable and the mounted folders and database must be writable by that user. Docker receives the optional Garmin key through runtime environment variables; `.env`, databases, and activity files are excluded from the image.

### Migrate an existing database once

Stop the current app server before switching to Docker. If you already have `activities.sqlite3`, copy it with SQLite's backup API so saved segments and any committed WAL data are preserved:

```bash
uv run python - <<'PY'
import sqlite3
from contextlib import closing
from pathlib import Path

source = Path("activities.sqlite3").resolve()
target = Path("storage/activities.sqlite3")
target.parent.mkdir(parents=True, exist_ok=True)
if not source.is_file():
    raise SystemExit("No existing database found; skip migration for a fresh setup.")
if target.exists():
    raise SystemExit("Destination already exists; migration cancelled to avoid overwriting it.")
with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
    with closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
print("Database copied. The original was preserved.")
PY
```

After migration, add the following to `.env` so your local `uv` commands use the same database as Docker:

```dotenv
GARMIN_DB_PATH=storage/activities.sqlite3
```

For a fresh setup, you can set this path without migration; the first server startup imports the mounted activity files. Compose overrides the database path inside the container to `/data/activities.sqlite3`. Original FIT/GPX files live in `storage/activities/` (mounted at `/data/activities`), and exports stay in `analysis/`.

### Move an existing activity directory once

With the app stopped, move the old root-level directory into storage. Do this before creating `storage/activities/`; never overwrite an existing destination:

```bash
docker compose stop app
mkdir -p storage
uv run python - <<'PY'
from pathlib import Path
source = Path("activities")
target = Path("storage/activities")
if not source.is_dir():
    raise SystemExit("No legacy activity directory to move.")
if target.exists():
    raise SystemExit("Destination exists; reconcile the directories without overwriting files.")
source.rename(target)
PY
docker compose up --build -d --force-recreate
```

Existing database references such as `activities/123.fit` resolve to the new directory automatically. No reimport or database replacement is needed. The container now uses only the `storage/` mount for persistent personal data, plus the separate `analysis/` mount for generated exports. Local commands default to `storage/activities/` even when using an older project-root database.

### Start and manage the container

```bash
docker compose up --build -d
docker compose logs -f app
docker compose ps
```

Open <http://127.0.0.1:8001>. Set `APP_PORT` in `.env` to change this port, then recreate the container with `docker compose up -d`. Compose allows segment editing at both `localhost` and `127.0.0.1` on the published port, while keeping cross-origin mutations blocked. The container listens on `0.0.0.0:8000` internally; the published port is bound only to your computer's localhost.

Run CLI commands against the same mounted data:

```bash
docker compose run --rm app import
docker compose run --rm app fetch
docker compose run --rm app export-csv
docker compose run --rm app export-map
```

These commands do not start another web server or matching worker. Fetching requires a valid `GARMIN_API_KEY` in your runtime environment or Compose's `.env`. The running server automatically matches newly imported activities to saved segments.

To rebuild after changing the application, use `docker compose up --build -d`. To stop it, use:

```bash
docker compose down
```

Host folders are preserved when containers are removed. The app handles SIGTERM and gives the matching worker time to stop; interrupted jobs resume on the next startup. The container has a health check, and the restart policy is `unless-stopped`. A first-time bulk import may remain in the health check's starting state for several minutes.

Run only one server per database. Stop the container before running a local `uv run python app.py serve` against the same database. Prefer `docker compose run` for CLI operations while using Docker. Stop the container before local `uv` commands that modify its database, avoiding concurrent SQLite access across the host/container boundary.

### Back up container data

All persistent container data is under `storage/`: the database, `activities/`, `routes/`, and backups. Create a consistent SQLite backup in that folder:

```bash
docker compose exec app python -c 'import sqlite3; source=sqlite3.connect("/data/activities.sqlite3"); target=sqlite3.connect("/data/activities-backup.sqlite3"); source.backup(target); target.close(); source.close()'
```

The backup appears at `storage/activities-backup.sqlite3` on your computer. This command refreshes that backup file; copy dated backups elsewhere if you need history. Use SQLite's backup API rather than copying only the live database file, because committed data may still be in its WAL file. For a complete backup, stop the app and copy the whole `storage/` folder, including both original-file directories. Keep `storage/` private; it is ignored by Git.

## Optional exports for analysis

Generate the legacy CSV of session metadata with:

```bash
uv run python app.py export-csv
```

Generate a standalone Folium map from all FIT files with:

```bash
uv run python app.py export-map
```

These commands write `analysis/activities.csv` and `analysis/activities_map.html` respectively.

## Backend organization and development

`app.py` remains the CLI entry point, so all commands above are unchanged. Backend code lives in the `garmin_library` package:

| Modules | Responsibility |
| --- | --- |
| `config`, `context`, `database`, `errors` | Immutable settings, explicit application dependencies, SQLite setup/upgrades, shared errors |
| `geometry` | Coordinates, timestamps, and GPS discontinuities |
| `activities`, `garmin`, `exports` | FIT/GPX parsing and imports, paced Garmin downloads, generated analysis files |
| `segments`, `destinations`, `routes`, `route_matching` | Feature logic, feature SQL, and background processing |
| `http` | Shared HTTP transport/security and separate feature endpoint modules |
| `server`, `cli` | Server and worker lifecycle, argument parsing, and command dispatch |

Shared infrastructure does not import feature modules; features do not import HTTP or CLI code. Configuration is passed through an `AppContext` rather than mutable path globals, and each request or worker opens its own SQLite connection. Importing the package does not load `.env`, create a database, start workers, or contact Garmin. CLI startup loads `.env` with existing environment values taking precedence. Tests construct settings explicitly so temporary libraries remain isolated from personal storage.

When verification is explicitly authorized, run the focused suite with:

```bash
uv run python -m unittest discover -s tests -v
```

The suite uses temporary databases and source files, ephemeral localhost HTTP servers, and mocked Garmin responses. The HTTP fixtures capture the pre-refactor response contracts with generated timestamps normalized. Worker lifecycle checks exercise actual background processing and SIGTERM shutdown in a subprocess. No live Garmin fetch is required. Local socket tests need permission to bind localhost in restricted environments.

## Database contention and transaction logs

SQLite in WAL mode supports concurrent readers but still has one writer per database file, including across CLI containers and the web server. The application logs write transactions with UTC time, connection ID, PID, thread, command, operation, and job ID when available. It never logs SQL text, parameters, GPS points, credentials, or database paths through transaction diagnostics.

At the default `GARMIN_LOG_LEVEL=INFO`, lock retries, transaction errors, and writes taking at least one second produce warnings. A background watchdog also reports slow work **while it is running**, first after one second and subsequently about every 30 seconds. Transactions using explicit `BEGIN IMMEDIATE` report lock acquisition time (`wait_ms`) separately from lock holding time (`hold_ms`), plus commit/rollback outcomes and SQLite error codes/names. For implicit writes and scripts, `elapsed_ms` can include waiting and statement execution; `wait_ms`/`hold_ms` remain unknown, and `observed_hold_ms` covers only the period observed after a write statement returns. A `write_statement` or `script` warning alone does not prove the connection owns the write lock.

Inspect the running app with:

```bash
podman compose logs -f app
```

Set `GARMIN_LOG_LEVEL=DEBUG` in `.env` to include routine transaction request/acquisition/commit/rollback events. Direct CLI commands read that setting at startup; an existing Compose app needs recreation to pick up the environment change. `INFO` is the normal setting to avoid excessive routine logs.

Coverage aggregation uses the generation/section index, calculates medians and interval unions in a read snapshot, and publishes at most 50 sections per write transaction. Dirty-section revisions prevent publication from clearing newer changes. Final coverage scale calculations also run outside the writer lock. Activity imports prepare data first, and planned route uploads write and sync their original GPX before taking the lock. Child indexes avoid full coverage-table scans during cascade deletes.

Matching workers retry entire short database transactions, rolling back before retrying SQLite busy/locked errors (including stale snapshots). Each attempt waits at most 250 ms for the lock, with five attempts and bounded backoff. Once that budget is exhausted, workers keep unfinished work retryable and try recovery from their guarded loop; failure-reporting writes cannot terminate the worker. Non-lock failures remain visible as failed jobs. Stop requests interrupt backoff, and revision checks run again inside publication transactions. SQLite connections are still owned by their request, command, or worker; no connection is shared between threads.

Installing this update adds indexes and a revision column/triggers for the dirty queue without replacing activities, definitions, or published matches. Index creation needs a write lock during migration. After deployment, jobs left **processing** by the previous server resume automatically. Previously **failed** segments still need editing/saving to retry; planned routes have **Retry matching**. No regional downloads or map rebuilds are required for these changes.

## Data and secrets

- `storage/activities/` contains source FIT and GPX files. `GARMIN_ACTIVITIES_PATH` can override this directory for direct `uv` usage; relative values are resolved from the project root.
- The configured SQLite database contains the searchable activity index, track points, saved segment definitions, cached traversals, destination identities/names, and planned routes/notes/collection order. Back it up together with the adjacent `routes/` directory of original uploads. The default `activities.sqlite3`, root `routes/`, and Docker's `storage/` folder are ignored by Git. Ignore custom data locations too if they are inside the repository.
- `GARMIN_API_KEY` should be kept private and is never written by the application.
- `.env` is loaded automatically and is ignored by Git.

## Sporting categories

**Categories**, between Segments and Destinations, separates an activity's purpose (Training,
Competition, Commute, Errands, Leisure), session labels (such as Endurance, Long run,
Intervals, or Recovery), and intensity. An activity can have one purpose, several
session labels, and one intensity label. Unknown means unassigned; the system does
not force every activity into a category. Create custom labels, rename labels, or
archive them under **Manage labels**. Archived labels retain historical assignments.
A label's dimension and optional sport restriction stay fixed after creation.

Choose **Analyze existing activities** to analyze the originals already on disk.
There is no Garmin request and no map rebuild. Progress reports completed,
processing, pending, and failed activities; **Retry failures** retries failed jobs.
Newly imported activities queue automatically. **Recalculate suggestions** reuses
cached training summaries for previously analyzed activities. Interrupted jobs
resume when the local app server restarts. No historical file scan runs during
schema migration.

Suggestions remain separate from confirmed labels. Review them in Categories or
expand **Sporting categories** in a track's Overview. Review rows place activity details, category review, and a map side by side.
Preview maps use the same OpenStreetMap tiles as the main viewer and show the route
with start/end markers. Maps load only near the viewport and are released when
scrolled away. Click the map or **Open track** to open that activity. GPS gaps stay
separate; indoor activities show a fallback, and a route outline remains available
if the map library cannot load.

Browser **Back** and **Forward** navigate between app views and selected tracks.
Returning to Categories restores its tab, activity page, and scroll position.
The URL identifies the current view or track, so refreshing a track link retains
the selected activity. Accept individual suggestions,
reject them, or assign labels manually. Mark each dimension reviewed, including
an empty selection, so learning can distinguish an explicit decision from missing
feedback. Saving category edits keeps remaining suggestions actionable; editing a
group reopens its review. Use **This group is fully reviewed** when all of its labels have been decided,
or choose **Confirm activity** to finish Purpose, Session, and Intensity together.
The editor shows suggestions first, category controls second, and save/confirmation
actions last. **Save categories** keeps review open and shows a saved message;
**Confirm activity** uses the selected labels, dismisses remaining suggestions, and
shows **Activity confirmed**. Review editors and map previews stay open across
Save, Accept, and Reject actions. Accepting one of several session suggestions confirms that label without
rejecting the remaining session suggestions; complete the session review when ready.
**Clear labels and review** makes the activity unreviewed again. Rejected
suggestions stay suppressed until their evidence changes. For bulk changes, select
activities on the current page, choose acceptance or a manual label, and review the
preview before applying. Conflicting purpose/intensity suggestions and incompatible
sports are skipped; concurrent edits are reported per activity.

The initial patterns suggest long runs/rides, endurance, explicit recorded interval
sessions, and possible commutes. Long runs use the preceding 180 days of running (at least ten examples), the
75th duration percentile, and a minimum of 60 minutes. Cycling labels such as
Long ride, Short ride, Medium ride, and Endurance are learned from your completed
session reviews. There is no fixed kilometre boundary for these labels, and a ride
is not called Long ride solely because it took more than two hours. If comparable
reviewed examples are insufficient, no learned session label is suggested. Ordinary automatic distance laps do not establish
intervals. Recurring journeys suggest a possible commute after at least five distinct
prior dates, mostly weekdays, departing within 90 minutes of the activity's local
departure time. Intent, including competition and recovery, still needs confirmation.

After 20 independent reviewed recordings exist for a sport and dimension, a local
scikit-learn nearest-neighbour model can suggest purpose and session labels. It
first rejects examples whose distance or active duration differs by more than a
factor of two, then takes up to five examples within a fixed similarity distance
of 1.0. Length and duration use logarithmic scales, destination indicators have
bounded weights, and missing sensor channels use training-set medians rather than
measured zeros. A channel absent from all examples is excluded. These conservative
heuristic thresholds are not calibrated probabilities.

At least three comparable positive examples and 85% distance-weighted support are
required. Vote weight is `1 / (distance + 0.1)^2`; close examples therefore cannot
be outvoted merely because unrelated examples are more numerous. Learned Commute
suggestions additionally require matching start/end destinations (either direction).
The recurring-journey rule also checks comparable distance and duration. When
there is insufficient relevant evidence, the classifier abstains and the review
editor explains why. Linked examples show whether they support the label, their
similarity distance, and vote weight. Your confirmed labels stay authoritative.

Garmin exports named `<id>_ACTIVITY.fit` now retain the numeric activity identity
instead of importing every such file as `ACTIVITY`. Existing rows and source files
are preserved. For classification, imports with the same known Garmin identity,
start time, distance, and duration count as one recording. A consistent confirmed
review of the same recording can supply suggestions directly; conflicting reviews
require a manual decision and never get silently merged. Duplicate recordings do
not become independent votes or count towards the 20-example threshold.

The server queues one derived-suggestion refresh when the classifier version changes.
Older classifier suggestions are hidden while that refresh runs, so outdated
recommendations do not remain actionable.
Existing sensor summaries are reused; source files, confirmed categories, review
flags, and rejections are preserved. No Garmin fetch, full reimport, regional map
build, or personal-data deletion is needed. No data is sent to an ML service.

Configure **Personal zones** separately by sport and effective date. Enter the four
increasing heart-rate (BPM) and/or power (watts) boundaries where Zones 2–5 begin,
and select the preferred source. Zone 1 is below the first boundary. The alternative
source is used only when it also has configured boundaries and enough measurements.
No age-derived defaults or speed-based physiological zones are assumed. A dominant
zone needs at least 70% of measured time, with valid measurements covering at least
70% of the activity's active duration; otherwise intensity is Mixed or unavailable.
Timed gaps over 30 seconds and recorded timer pauses are excluded from measurements.
Use effective dates to retain historical boundaries. Journey patterns default to
Europe/Berlin time; change the IANA timezone in these settings if needed.

Analysis supports FIT heart rate, power, speed, cadence, altitude, laps, timer events,
and recorded workout-step intensity, including non-GPS indoor records. GPX supports
available timestamps and heart-rate/cadence/power extensions. Missing sensors stay
unknown. Compact summaries, zone histograms, and lap summaries are stored in SQLite;
original files remain untouched. Cached summaries permit zone recalculation without
rereading unchanged originals. Confirmed labels and review history survive reimport
and activity sport corrections. Retained labels from another sport remain editable;
new incompatible assignments are rejected.

Tracks displays confirmed badges and pending-review indicators. Category filters
apply to Tracks and Summary totals/period comparisons. Session labels overlap, so
summing individual session-category totals can count the same activity more than once.
Back up SQLite to preserve custom labels, assignments, rejections, and personal zones.

The local HTTP interfaces are `/api/categories` (definitions),
`/api/categories/review` (paged review/all activities), `/api/categories/bulk`,
`/api/category-settings` (historical zones/timezone), `/api/category-analysis`
(status and explicit analysis/retry actions), and `/api/track/{id}/categories`
(review and assignments). Mutations require same-origin requests and current revisions
where editing existing data. Workers calculate outside write transactions and publish
only when their activity and global analysis revisions still match. Category work is
independent of segment, route, and street/path matching.

## Training planner

Open **Training**, directly below Summary, to plan Monday–Sunday weeks. Navigate
between weeks or choose any date in the desired week. Add several sessions on a
day, or use **Flexible this week** until you decide on a date. Editing the planned
date moves a session, including across week boundaries; the order buttons move it
within its day or flexible area.

Each session has a title, sport, optional duration (minutes), distance (kilometres),
ascent (metres), category labels, planning notes, and an optional existing route.
Targets remain independent of the route's geometry and notes. All supported sports,
including Ski touring and Cross-country skating, are available. Archived or
sport-specific categories already attached to a plan remain visible; newly assigned
labels must be active and compatible with the sport. Choose at most one purpose
and intensity label, plus any number of session labels.

Use **Training → Import JSON** to paste sessions or upload a `.json` file. Choose
**Insert example** for a template using the selected week. Preview the dates,
targets, categories, and duplicate handling, then select **Import sessions**.
The right-aligned **Download schema** link saves
[`training-import.schema.json`](web/training-import.schema.json), a JSON Schema
(Draft 2020-12) describing the supported version 1 input forms, fields, units,
and mutually exclusive aliases. It is also served at `/training-import.schema.json`.
The schema documents structural validation; the server additionally checks real
calendar dates, Monday weeks, available sports, category compatibility, and route
references. Imports use ordinary JSON, without JSON-LD processing.
For example:

```json
{
  "version": 1,
  "week_start": "2026-12-14",
  "sessions": [
    {
      "title": "Easy endurance run",
      "sport": "running",
      "date": "2026-12-15",
      "duration_minutes": 45,
      "distance_km": 8,
      "categories": ["Training", "Endurance"],
      "notes": "Keep the effort comfortable."
    },
    {
      "title": "Flexible ski tour",
      "sport": "ski_touring",
      "duration_minutes": 90,
      "ascent_m": 600
    }
  ]
}
```

The UI also accepts a single session object or an array of sessions. A session
without `date` is flexible in its `week_start`, falling back to the document's
week or the week selected in the UI. Flexible weeks must start on Monday. Dated
sessions belong to the week containing their date, so a batch can span weeks.
Only `title` and `sport` are required for dated sessions; targets, notes,
categories, and an existing `route_id` are optional.

Category names must match existing active categories for that sport (case is
ignored); imports do not create categories. Alternatively, supply `labels` as an
array of category IDs. Native fields `scheduled_date`, `duration_s`, and
`distance_m` are also accepted, but do not combine them with their equivalent
`date`, `duration_minutes`, or `distance_km` fields. Targets must be JSON numbers;
duration and distance must be positive, while ascent may be zero.

Each import supports up to 100 sessions and a 1 MiB request. All rows must be
valid before anything is inserted. Confirmation revalidates the preview and adds
the batch atomically. Exact duplicates within the batch or already in the planner
are skipped, including completed plans; existing sessions are never overwritten.
Imported sessions start as planned with no linked recordings. If a request fails
or its preview becomes stale, preview again before retrying.

For local API clients, send the document object to
`POST /api/training/import/preview`, then send the same document with the returned
`preview_token` to `POST /api/training/import`. Both endpoints use the existing
same-origin mutation protections. Unlike the UI, the API expects the document
object containing `sessions`; specify `week_start` for flexible sessions.

The calendar shows planned targets and totals from linked recordings. Actual
recordings belong to their planned item's week even if performed earlier or later;
the actual recording date is shown. Skipped plans do not contribute target totals.
Missing measurements display **Unavailable**, not a fabricated zero. Ascent is an
estimate derived from stored elevation pairs, excluding GPS/time discontinuities
and implausible vertical jumps. It can cover only part of a recording; no full
sensor backfill or original-file modification is performed.

After an activity is imported, open the planned session and review **Link recorded
activities**. Suggestions consider the same sport within three days of a planned
date, or the flexible week plus three days on either side. The planned day/week
comes first, then available fresh route matches, target differences, and shared
confirmed categories. The visible candidate page also refines comparisons using
available ascent. These are reviewable candidates, not probabilities or automatic
links. This matching is separate from the category-learning model and does not
alter actual category labels or review state.

Use **Search all dates** to find another recording, optionally including other
sports. Select one or several recordings; the comparison shows their combined
metrics alongside existing links before **Link selected recordings**. A recording
can belong to only one training item, including known duplicate Garmin imports.
Already linked recordings identify their owner so you can unlink them there first.
Indoor recordings without GPS can be linked normally. Mismatched sports remain
visible with a warning and are never silently unlinked after a correction.

Confirming a link marks the session completed regardless of whether all targets
were achieved; differences remain visible. You can also complete a session manually
without a recording. Removing the last recording returns the item to planned,
unless it was explicitly completed manually. To skip a session, unlink recordings
first; reopen a skipped session before linking. Rejecting a candidate hides it
until matching inputs change. Notes, titles, and ordering do not reset rejections;
manual search can still find rejected recordings.

**Copy this week** and **Copy session** create independent plans in a target week,
preserving weekday/flexible placement, labels, targets, route association, and notes.
They do not copy completion, recordings, or rejected candidates. Source revisions
prevent copying an outdated week. Deleting a planned session preserves recorded
activities; deleting a planned route clears its optional association.

Tracks → Overview shows a recording's planned training session with a link back to
its week. Browser Back/Forward and URLs such as
`#training?week=2026-12-14&item=<id>` retain the selected week and session. Unsaved
plan edits are protected during navigation.

Training definitions, links, and rejections live in SQLite and should be included
in database backups. FIT/GPX reimport preserves existing training associations and
bumps linked item revisions so stale edits cannot overwrite newer state. Training
mutations use same-origin protection, revision checks, and short retryable writes;
derived ascent and comparisons run outside write transactions. Schema setup adds
empty planner tables and does not fetch from Garmin or start a matching worker.

Local endpoints include `GET /api/training?week=YYYY-MM-DD`, training item CRUD under
`/api/training/items`, and per-item `/suggestions`, `/activities`, `/rejections`,
`/order`, and `/copy`. Whole-week copying uses
`POST /api/training/weeks/{monday}/copy`; reverse associations use
`GET /api/track/{id}/training`. Editing, linking, deleting, and copying existing
items require their current revision. Week copies require the source item revision
map. The initial planner has no structured interval builder, recurring schedules,
automatic plan generation, or Garmin publishing.
