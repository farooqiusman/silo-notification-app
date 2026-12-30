# Silo notifications with Bark and Apprise

A Python worker checks [Silo's v2 admin queue](https://github.com/Silo-Server/silo-server/blob/main/docs/architecture/api-contract.md) every 10 seconds by default and sends new requests to [Bark](https://github.com/Finb/bark-server) or [Apprise API](https://github.com/caronc/apprise-api), or both. Each **New media request** alert includes the Silo username, title, media type and year when available. If username lookup fails, the alert uses the account ID. When Silo supplies a TMDB poster path, Bark downloads the poster directly from image.tmdb.org on your phone. No Silo key is sent to TMDB or Bark. All statuses and sources are included, including auto-approved and watchlist requests.

## Setup

### 1. Choose a notification service

Bark is the default. For Apprise only, configure the API below, then skip to step 3. For both services, complete both setups.

#### Apprise API

1. Run [Apprise API](https://github.com/caronc/apprise-api#readme) separately. In its web interface create a saved configuration, add your destinations, and test delivery there.
2. Copy the full notification endpoint into `.env` in step 3. Replace the example hostname and configuration key. Use HTTPS and treat this URL as a secret. The bridge expects an HTTP endpoint, not a plugin URL such as `discord://`.
3. Optionally supply a tag to select destinations. Use a specific tag if your Apprise server requires one.

```dotenv
NOTIFICATION_PROVIDER=apprise
APPRISE_URL=https://apprise.example.com/notify/YOUR_CONFIG_KEY
APPRISE_TAG=
```

Choose `both` to keep Bark enabled too. Apprise receives the title, requester and media details. When Silo supplies a poster path, the bridge includes a TMDB image URL as an [Apprise attachment](https://github.com/caronc/apprise-api#readme). Allow the Apprise server to reach `image.tmdb.org` and enable attachments. Display depends on the destination. Missing posters produce text-only alerts. If Apprise rejects the request with HTTP 400, 413 or 415, the bridge retries once without the image. **Bark encryption does not protect the Apprise copy.** Choose trusted destinations. iOS links and nightly removal are Bark-only features.

#### Bark server

If you already run Bark, skip to step 2. Otherwise, install Docker with Compose v2 and follow the [official Bark server installation and configuration guide on GitHub](https://github.com/Finb/bark-server#readme). The server runs separately from this bridge. It needs outbound access to Apple Push Notification service (APNs).

### 2. Get your Bark device key

#### iPhone

1. Download [Bark – Custom Notifications from the App Store](https://apps.apple.com/app/id1403753865). The [Bark iOS GitHub repository](https://github.com/Finb/Bark#readme) has usage examples and source code.
2. Open Bark and allow notifications. If your server is only accessible on your home network, connect to your home Wi-Fi first.
3. In Bark's server list, use **+** to add your self-hosted server. Enter its base URL, such as `https://bark.example.com`, and save it. If you already added it, select that server.
4. Find the example push URL for **your server**. Check the hostname before copying anything. The default public server may have a different key.
5. Copy the key from the URL. For a server hosted at the root of its domain, the key is the first segment after the hostname and optional port.

For example, given `https://bark.example.com/EXAMPLE_DEVICE_KEY/title/body?group=example`, use these values in step 3.

```dotenv
BARK_URL=https://bark.example.com
BARK_DEVICE_KEY=EXAMPLE_DEVICE_KEY
```

Replace the example key with yours. Leave out the slashes, title, body and query parameters. Keep both the key and the full push URL private. Anyone with the URL and access to the server can send alerts to your phone.

#### Android

[Official Bark](https://bark.day.app/en-us/) uses Apple's APNs and has no official Android client. There is no Android device key setup for this bridge. For Android, use Apprise with an Android-compatible destination such as ntfy.

### 3. Configure the bridge

Install Docker with Compose v2 if needed. From the project directory, copy [example.env](example.env) to `.env`. Skip the copy if you already have a `.env` file.

```sh
cp example.env .env
```

Edit `.env` locally. Keep both keys private. Use HTTPS where possible.

| Setting | Value |
| --- | --- |
| SILO_URL | Silo base URL, e.g. http://host.docker.internal:8090 |
| SILO_API_KEY | Admin account API key with [admin:monitor:read](https://github.com/Silo-Server/silo-server/blob/main/docs/api-keys-api.md) scope, without the Bearer prefix |
| NOTIFICATION_PROVIDER | `bark` (default), `apprise` or `both` |
| APPRISE_URL | Full notification endpoint, required for Apprise |
| APPRISE_TAG | Optional tag filter |
| BARK_URL | Self-hosted Bark base URL, e.g. http://host.docker.internal:8080 without /push or a device key |
| BARK_DEVICE_KEY | Device key shown in the phone's Bark app for this server |
| SILO_DEEP_LINK_ENABLED | Open Silo on iOS when tapping a media alert. Defaults to `true`. Set to `false` to disable. |
| POLL_SECONDS | Positive integer, default 10 |
| SILO_CLEANUP_APPROVED_MEDIA | Defaults to `true`. Set to `false` to stop nightly removal requests. |

### Opening media on iPhone

Install Silo and sign in to the same server. Tap a new media alert to open the library item if Silo supplied a library content ID. Otherwise, [Silo for iOS](https://github.com/Silo-Server/silo-apple/blob/main/iosApp/iosApp/ContentView.swift) opens Search with the title filled in. Pending requests may have no library results. These links do not open the approval screen. Bark encryption also protects the link. Startup tests have no link.

### Message retention

On the first poll after midnight (Docker host time via `/etc/localtime`), the bridge checks Silo for approved movies and series, including those already queued, downloading or completed. It catches up after downtime. Pending, cancelled and declined requests and startup tests are left alone.

Check the last night’s activity with `docker compose logs --since 24h bridge | grep -Ei 'cleanup|approved|removal'`. Startup shows the container timezone and whether cleanup is enabled. Nightly logs list approved IDs and titles (IDs only with Bark encryption), missing IDs, and accepted and failed removal counts. An accepted removal confirms server acceptance only. A failed removal does not block other alerts in the batch.

The legacy `SILO_CLEANUP_APPROVED_SERIES` setting applies to both types if the new setting is absent. Previously tracked series remain eligible. Movie alerts sent before this update lack tracking IDs and cannot be removed retroactively.

Only movie and series alerts sent while cleanup is enabled have tracked IDs. The state volume stores request IDs and random Bark IDs. Use a separate volume for each server and phone. The [Bark server](https://github.com/Finb/bark-server/blob/master/apns/apns.go) sends a silent deletion request to [Bark on iOS](https://github.com/Finb/Bark/blob/master/Bark/AppDelegate.swift). Use current versions of both. The random ID and delete flag travel outside the encrypted content, so use HTTPS. Server acceptance does not guarantee iOS background delivery. Failed submissions retry on subsequent polls.

Use ports published on the Docker host for host.docker.internal. For remote hosts use their reachable DNS names or IPs. Localhost inside the worker points to the worker itself. If using Docker service names, attach the bridge to the same external Docker network as those services.

The bridge can use a LAN address such as `http://192.168.0.78:8080` for `BARK_URL` if it reaches the same Bark server you registered on your iPhone. Use your actual published port.

### 4. Optional end-to-end encryption for Bark

Encryption is off by default. To enable it, use the same **secret encryption key** in the bridge and on your iPhone. Keep your existing `BARK_DEVICE_KEY` for routing. Never reuse it or the Silo API key as the encryption key.

1. Run this command once to generate a 32-character AES256 key. Docker starts a temporary Python container with networking disabled, prints the key and removes the container. No local Python installation is required. Keep the output private.

   ```sh
   docker run --rm --network none python:3.13-slim python -c "import secrets; print(secrets.token_urlsafe(24))"
   ```

2. In Bark's encryption settings, select **AES256**, **GCM** and **noPadding**. Paste the generated text into **Key** and save. If Bark requires an IV to save, use its generator or enter 12 random ASCII characters. The bridge supplies a fresh IV with every GCM or CBC push, overriding the saved IV. There is no IV to copy into the bridge.
3. Add or update these lines in `.env`. Paste the same generated text after the last equals sign. Use the literal text without decoding it.

   ```dotenv
   BARK_ENCRYPTION=true
   BARK_ALGORITHM=AES256
   BARK_MODE=GCM
   BARK_ENCRYPTION_KEY=
   ```

4. Rebuild using step 5, even if the worker was already running. Check for `Bark encryption enabled (AES256-GCM)` and verify a new request on your phone. Bark accepting a push only confirms submission. If the phone displays “Decryption Failed”, compare the key, algorithm and mode on both sides and check that the server forwards the IV.

With `BARK_ENCRYPTION=true`, the key is required. The algorithm and mode default to AES256 and GCM. Invalid settings stop startup. Encryption errors never trigger a plaintext retry. Set `BARK_ENCRYPTION=false` to disable encryption.

| Algorithm | Required ASCII key length | Random bytes for the generator above |
| --- | --- | --- |
| AES128 | 16 | 12 |
| AES192 | 24 | 18 |
| AES256 | 32 | 24 |

Padding follows the [Bark app settings](https://github.com/Finb/Bark/blob/master/Controller/CryptoSettingViewModel.swift) automatically. GCM authenticates the message and uses no padding. CBC and ECB use PKCS7 for compatibility. CBC uses a 16-character IV. ECB has no IV and reveals repeated patterns. Neither legacy mode authenticates the message. Prefer GCM.

**What stays private.** The bridge [encrypts the notification](https://github.com/Finb/Bark/blob/master/docs/en-us/encryption.md) before sending it. The phone decrypts the title, message, group and poster URL. The encryption key stays on the bridge and phone. The Bark server still receives the device key, IV when applicable, and ciphertext. The phone separately fetches the poster from TMDB. Encrypted mode omits usernames and media titles from bridge logs.

**Protect both directions with HTTPS.** Use `https://` URLs with trusted certificates for both `SILO_URL` and `BARK_URL` to protect API requests, credentials and responses in transit. Bark encryption only covers outgoing notification content. An HTTP LAN connection still exposes API traffic. Silo and the bridge process request details in plaintext.

### 5. Start and test the bridge

Run these commands from the project directory. Compose reads `docker-compose.yaml`, builds the image from `Dockerfile`, and starts the worker.

```sh
docker compose up -d --build
docker compose logs -f bridge
```

Each time the bridge starts, it sends each enabled service one **Test** notification with the message “Hello from Silo notification app” using Bark encryption for the Bark copy when enabled. If the test fails, the bridge logs a warning and continues polling without retrying the test.

On first startup, wait for “Watching for new Silo requests”, then request a movie in Silo. Check the phone and look for “Bark accepted request” or “Apprise accepted request” after the next poll. HTTP 401 or 403 from Silo suggests checking the key and its scope.

## Operation

Each enabled service polls Silo separately and skips existing requests on its first successful poll. A named volume stores a separate last processed ID for each service across restarts. Run one worker per queue. Failed pushes block later requests for that service until the next successful retry. A lost response or a crash before saving can duplicate a push. If the last ID disappears from Silo's history, older entries can replay. Removing the state volume resets the baseline.

Compose mounts ./src read-only at /app. Edit src/bridge.py locally and run `docker compose restart bridge` to reload. After changing .env run `docker compose up -d --force-recreate`.

Install the Python dependency from the Dockerfile in your test environment. Run the local tests with `python3 -m unittest discover -s tests`. No live credentials are needed.
