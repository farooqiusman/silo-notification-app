# Silo to Bark

A Python worker checks [Silo's v2 admin queue](https://github.com/Silo-Server/silo-server/blob/main/docs/architecture/api-contract.md) every 30 seconds and sends new requests to [Bark](https://github.com/Finb/bark-server) via JSON POST to /push. Each **New media request** alert includes the Silo username, title, media type and year when available. If username lookup fails, the alert uses the account ID. When Silo supplies a TMDB poster path, Bark downloads the poster directly from image.tmdb.org on your phone. No Silo key is sent to TMDB or Bark. All statuses and sources are included, including auto-approved and watchlist requests.

## Setup

1. Install Docker with Compose v2. For a new installation, copy [example.env](example.env) to `.env` from the project directory. Skip this step if `.env` already exists.

   ```sh
   cp example.env .env
   ```

2. Edit `.env` locally. Keep both keys private. Use HTTPS where possible.

| Setting | Value |
| --- | --- |
| SILO_URL | Silo base URL, e.g. http://host.docker.internal:8090 |
| SILO_API_KEY | Admin account API key with [admin:monitor:read](https://github.com/Silo-Server/silo-server/blob/main/docs/api-keys-api.md) scope, without the Bearer prefix |
| BARK_URL | Self-hosted Bark base URL, e.g. http://host.docker.internal:8080 without /push or a device key |
| BARK_DEVICE_KEY | Device key shown in the phone's Bark app for this server |
| POLL_SECONDS | Positive integer, default 30 |

Use ports published on the Docker host for host.docker.internal. For remote hosts use their reachable DNS names or IPs. Localhost inside the worker points to the worker itself. If using Docker service names, attach the bridge to the same external Docker network as those services.

3. Run these commands from the project directory. Compose reads `docker-compose.yaml`, builds the image from `Dockerfile`, and starts the worker.

```sh
docker compose up -d --build
docker compose logs -f bridge
```

Wait for “Watching for new Silo requests”, then request a movie in Silo. Check the phone and look for “Bark accepted request” after the next poll. HTTP 401 or 403 from Silo suggests checking the key and its scope.

## Operation

The first successful poll skips existing requests. A named volume stores the last processed ID across restarts. Run one worker per queue. Failed pushes block later requests until the next successful retry. A lost response or a crash before saving can duplicate a push. If the last ID disappears from Silo's history, older entries can replay. Removing the state volume resets the baseline.

Compose mounts ./src read-only at /app. Edit src/bridge.py locally and run `docker compose restart bridge` to reload. After changing .env run `docker compose up -d --force-recreate`.

Run the local mock integration test with `python3 -m unittest discover -s tests`. No live credentials are needed.
