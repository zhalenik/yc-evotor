# Evotor installation webhook

Python receiver for the token issued to an installed Evotor Cloud application.
Configure the installation callback as HTTPS POST to `/api/v1/user/token` and choose Basic Auth.
Match the username and password in the developer portal to the receiver configuration.

The request contains string fields `userId` and `token`. HTTP 200 confirms a committed
SQLite transaction. Another delivery for the same user updates that user's encrypted
token. The receiver also serves the liveness check at `/healthz` and an optional
phone inventory interface at `/inventory/`.
[Webhook contract](https://developer.evotor.ru/docs/rest_api_webhooks_post_user_token.html)

## Container

Map the reverse proxy to container port 8080. Mount a persistent volume at `/data`
writable by UID 10001, and provide these variables from a private file or secret store.

- `WEBHOOK_USER` and `WEBHOOK_PASSWORD` hold dedicated inbound credentials.
- `TOKEN_ENCRYPTION_KEY` is a Fernet key. Generate it once and back it up separately
  from the volume. Reuse it across upgrades and rollbacks.
- `EVOTOR_CA_FILE` optionally names a mounted PEM file containing the official Evotor
  CA to add to system trust for outbound Cloud API requests.

Select a version tag to deploy. Each release also has a full commit tag and an image
digest. For rollback, select the previous digest and retain the volume and the key.

## Read access

Run `python read_cloud.py` inside the container after receiving the callback.
With multiple installations, pass `--user-id`. The command prints counts of stores,
devices, groups, products, available price and stock fields, and sales in the last
24 hours. An empty field count can indicate missing permissions or an empty catalog.
Use `--output /data/inventory.json` to create a private snapshot with names, IDs,
prices and quantities. Choose a new filename for each snapshot.
[Cloud API](https://developer.evotor.ru/docs/rest_overview.html)

## Read-only exchange check

Run `python read_exchange.py` from an interactive terminal with Python 3.13.
This standalone command uses the standard library. It prompts for the dedicated
exchange login and password with echo disabled and reports counts per store.
It sends a single login request, reads stores and devices, and queries the
catalog. Credentials and results are kept in memory for this invocation.

Use the connection profile for your authorized exchange account. The default
file is `private/exchange.json`. To use another location, pass `--profile PATH`.
The JSON object contains `client_id` and four relative service paths starting
with a slash: `token_path`, `stores_path`, `devices_path`, and `catalog_path`.
Keep the profile and vendor distribution outside version control.

## Retail inventory diagnostics

Run `python read_yclients.py --output private/retail.json` in a trusted terminal
with a private output directory. Enter a legacy partner key, login and password
at the hidden prompts. This flow uses a per-user session and does not support
the application JWT flow. Interactive verification stops the export. If the
user manages several branches, provide `--company-id` to select one.
The reader requires a single default sales warehouse. Missing quantities
stay null. The optional JSON contains private product and stock data.

`audit_stock.match_retail(cards, items)` compares preselected retail product
cards against the exported rows by valid GTIN. It includes disabled cards in
duplicate detection and suppresses deltas for uncertain matches or units.
Keep historical UUIDs and current balances separate. Never persist full marks
or the temporary result of `instance_key`.

`probe_product.new_probe` prepares a single disabled test item without barcodes
or stock. It performs no requests. No inventory write route is exposed.

## Physical counts

The mobile app runs inside the existing receiver behind same-origin HTTPS.
Forward the whole `/inventory/` prefix without rewriting it. Disable proxy
request-body logging. Keep the existing private volume and encryption key.
The inventory API stays closed until a snapshot is present at startup.

1. Export `read_yclients.py --all-warehouses` to a private JSON file. Two
   warehouses are expected. Supply a separate exchange export with `at` and
   `rows` holding product records, plus a reviewed JSON list of spot checks
   with `uuid`, `good_id` and `label` per item. Never include full marks.
2. With the receiver key available privately in the environment, run
   `python prepare_count.py private/yc.json private/cards.json private/focus.json private/counts.enc`.
   Use a dedicated random passphrase and keep it outside source control.
3. Install the encrypted file as `counts.enc` beside the token DB and restart
   the container. Preserve `counts.sqlite3`, the encrypted snapshot and the key
   together. A new snapshot starts independent spot, recheck and full counts.
   Export each mode before replacing the file. Old counts remain keyed to the
   previous snapshot and can be reopened by restoring that encrypted file.

The recheck opens by default and starts empty. It shows the first count as
reference only. An optional private Fernet-encrypted JSON file `recheck.enc`
beside `counts.enc` can extend the spot list. Use the same key, the snapshot
`version`, a unique ordered `items` array of catalog IDs including every spot
item, and optional `labels` keyed by ID for disambiguation. A version
mismatch ignores the file. Keep the list stable once scanning starts.

Scan a supported GS1 Data Matrix using the rear camera, a local photo or
a keyboard-mode scanner with Enter. Serve the entire inventory path over
HTTPS with camera access allowed for the current origin. The browser decodes
camera and photo input in a worker using the bundled ZXing reader. Only the
GTIN and serial are submitted from that reader. Images stay on the device.
The supported cosmetics profile uses a six-character serial. A linear
barcode only identifies the item. Duplicate protection uses a keyed digest
across both locations in each run. Counts have optimistic revision checks.
Manual quantity is additional to scanned units. The secondary store can
contain opened packs. Record their state and unit in the note. Review all
ambiguous matches and unit conversions before taking further action.
The count UI has no provider write operations. The snapshot is static.

## Discrepancy counts

The optional fourth mode uses a separate encrypted file named `reconcile.enc`
in the existing data volume. Build its JSON with
`prepare_count.reconciliation(base_sheet, yc, exchange, tasks, review)`
offline and encrypt with the same Fernet key. Each reviewed task supplies
`group` (difference, name, pack, or unpaired), `label`, `hint`, the exchange
UUID list `cards`, and a `good_id` except for unpaired items. Optional owner
review entries have a label and note. Keep the inputs and encrypted file
out of the repository. Validate and back up the mounted files before updating.

Restart to load. Reuse the exact same encrypted file when restarting a count.
Rebuilding it creates a fresh version with independent results. The original
counts and mark histories remain available. Confirm each warehouse separately.
Deferred items stay pending and unknown codes require manual confirmation.
The CSV includes both locations and a combined result after both are checked.
Review all candidates before a separate stock adjustment.

The reconciliation screen has a bulk finish preview per warehouse and
optionally per group. It covers the whole selected group across pages.
Confirm empty entries only after checking the entire physical area.
Known scans can be finalized at their scanned quantities. Saved, deferred,
reopened and unrecognized scans are protected. A concurrent change invalidates
the preview. Undo reopens only unchanged records from the most recent batch
in the same scope. The previous scan records are preserved.

Product and pack comparisons have their own answers, shared between both
warehouses. They never rename items or merge source records. Decisions,
revisions and batch membership are stored in the mounted count database.
The results CSV includes both the decision and the bulk completion flag.

## Tests and releases

Install `requirements.txt` and run `python -m unittest -v`.
For local camera tests, run `python install_reader.py` and `node test_camera.cjs`
with Node 22 or later. Docker installs the pinned reader at build time.
In the deployed container, run `TEST_STORAGE_DIR=/data python -m unittest -v test_receiver`
to check the mounted volume. Each HTTP test starts a loopback listener and creates
an isolated database and encryption key in a temporary directory.
Push a new `vMAJOR.MINOR.PATCH` Git tag for each test release. GitHub Actions runs the
HTTP contract tests in the image before pushing version and commit tags to GHCR.
