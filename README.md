# Evotor installation webhook

Python receiver for the token issued to an installed Evotor Cloud application.
Configure the installation callback as HTTPS POST to `/api/v1/user/token` and choose Basic Auth.
Match the username and password in the developer portal to the receiver configuration.

The request contains string fields `userId` and `token`. HTTP 200 confirms a committed
SQLite transaction. Another delivery for the same user updates that user's encrypted
token. The HTTP interface exposes only the callback and a liveness check at `/healthz`.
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

## Tests and releases

Install `requirements.txt` and run `python -m unittest -v`.
In the deployed container, run `TEST_STORAGE_DIR=/data python -m unittest -v test_receiver`
to check the mounted volume. Each HTTP test starts a loopback listener and creates
an isolated database and encryption key in a temporary directory.
Push a new `vMAJOR.MINOR.PATCH` Git tag for each test release. GitHub Actions runs the
HTTP contract tests in the image before pushing version and commit tags to GHCR.
