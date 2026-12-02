# Pneuma

Self-hosted drop zone for files and text: a temporary stop for moving things between your devices, not a place to store them. Drop in a file or text on one device, grab it from any of your other devices. It gets deleted when its time is up, or sooner if you remove it yourself. Everything stays on your server.

## How it works

1. **Set it up.** The first time you open Pneuma, it asks you to create an account. This is your admin account, and it's the only one that can change the app's settings.

   ![Setup](docs/setup.png)

2. **Drop something in.** Add a file or text. Check the preview, choose how long it should last before it's automatically deleted, and hit Submit.

   ![Home](docs/home.png)

3. **Grab it anywhere.** Log in on any other device that can reach your server, and it's already in your list. Copy text with one tap, or download an uploaded file.

   ![List](docs/list.png)

4. **Adjust settings (optional, admin account only).** Open Settings to change the upload limits and expiry times, or toggle registration to allow or block new accounts.

   ![Settings](docs/settings.png)

5. **It cleans itself up.** When an entry's time is up, it disappears from your list and is deleted from the server.

## Features

- **Files and text.** Drag and drop, paste (Ctrl+V), or pick a file. Text and files both get a preview before uploading.
- **Expiring entries.** Every entry has a time to live (TTL). Pick one per entry, or use the default. Expired entries are deleted from the server automatically.
- **Copy or download.** Text copies to your clipboard with one tap. Files download.
- **Live list.** The list updates on its own. Something dropped from your phone shows up on your computer within seconds of its successful upload.
- **Accounts.** Every user only sees their own entries. Registration can be turned off once everyone has an account.
- **Admin settings.** Change the maximum file size, maximum text length, default TTL and maximum TTL right in the app. No restart needed.

## Install

Pneuma runs in Docker. Use either Docker Compose (recommended) or `docker run`.

### Docker Compose

1. Create a directory for Pneuma and add a `docker-compose.yml`:

   ```yaml
   services:
     app:
       container_name: pneuma
       image: ghcr.io/navarroerk/pneuma:latest
       ports:
         - "6650:6650"
       volumes:
         - ./data/uploads:/app/uploads
         - ./data/db:/app/db
         - ./data/logs:/app/logs
       environment:
         - TZ=UTC
         - PUID=1000
         - PGID=1000
         # behind a reverse proxy? set this to the proxy's IP so rate limiting sees real client IPs
         # - FORWARDED_ALLOW_IPS=192.168.1.50
       restart: unless-stopped
   ```

2. Start it:

   ```bash
   docker compose up -d
   ```

3. Open `http://<your-server-ip>:6650` and create your admin account.

To update:

```bash
docker compose pull
docker compose up -d
```

Your data in `data/` is kept.

### Docker Run

From the directory where you want Pneuma's data:

```bash
docker run -d --name pneuma -p 6650:6650 \
  -v "$(pwd)/data/uploads:/app/uploads" \
  -v "$(pwd)/data/db:/app/db" \
  -v "$(pwd)/data/logs:/app/logs" \
  -e TZ=UTC -e PUID=1000 -e PGID=1000 \
  --restart unless-stopped \
  ghcr.io/navarroerk/pneuma:latest
```

To update, pull the new image, remove the container and run the same command again:

```bash
docker pull ghcr.io/navarroerk/pneuma:latest
docker rm -f pneuma
```

Your data in `data/` is kept.

## Settings

### Environment variables

| Variable              | Default | What it does                                                                                                                               |
| --------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `TZ`                  | `UTC`   | Timezone for the server logs, e.g. `America/Denver`. [List of timezones](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones)     |
| `PUID` / `PGID`       | `1000`  | The user and group that own the files Pneuma creates. Run `id` on your server to find yours.                                               |
| `FORWARDED_ALLOW_IPS` | not set | Only needed behind a reverse proxy. Set it to your proxy's IP so login rate limiting sees each device's real IP. See [Security](#security). |

### In the app

The admin can change these in Settings. They take effect right away.

| Setting             | Default     | Range                   |
| ------------------- | ----------- | ----------------------- |
| Registration        | On          | On or off               |
| Maximum file size   | 500 MB      | 1 MB to 50 GB           |
| Maximum text length | 5,000 chars | 1 to 1,000,000 chars    |
| Default TTL         | 2 hours     | 1 minute to 30 days     |
| Maximum TTL         | 2 hours     | 1 minute to 30 days     |

The default TTL can't be longer than the maximum TTL.

## Folders

| Folder         | What's in it                                                       |
| -------------- | ------------------------------------------------------------------ |
| `data/uploads` | Uploaded files, saved under random IDs instead of their real names. |
| `data/db`      | The database: accounts, settings, text entries and file details.   |
| `data/logs`    | Server logs.                                                       |

Files are deleted when they expire, so `data/uploads` only holds what's currently in someone's list. To store uploads somewhere with more space, like a NAS or a second drive, change the left side of the uploads volume to that path, e.g. `/path/to/storage:/app/uploads`. The folder must be writable by your `PUID` user.

## Tags

| Tag      | What it is                               |
| -------- | ---------------------------------------- |
| `latest` | The newest release.                      |
| `1.2.3`  | One exact release. Never changes.        |
| `1.2`    | The newest `1.2.x` release (fixes only). |
| `dev`    | Latest development build. May be broken. |

## Security

Pneuma has accounts, but over plain HTTP your password and login token travel unencrypted. Anyone else on the network could read them. Use HTTPS if anyone else shares your network, and always if it's reachable from the internet.

Passwords are hashed with Argon2, login tokens are stored hashed, and setup, login, registration and password changes are rate limited.

Ways to run it safely, and get HTTPS:

- **Home network only:** works as is over HTTP. Fine for a network that only you use.
- **[Tailscale](https://tailscale.com):** private access from anywhere through a VPN. Its `tailscale serve` command also gives you HTTPS.
- **Reverse proxy:** [Caddy](https://github.com/caddyserver/caddy), [Nginx Proxy Manager](https://nginxproxymanager.com) or [Traefik](https://github.com/traefik/traefik) give you HTTPS. Set `FORWARDED_ALLOW_IPS` to the proxy's IP.
- **[Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/) with Cloudflare Access:** HTTPS and a login without opening any ports.

If it's reachable from the internet, it is recommended to turn off Registration once all intended users have an account.

## Notes from the Developer

### Large uploads

Pneuma checks the file size while saving the upload and rejects anything over the limit. But the web framework receives the whole upload into a temporary file first, so an oversized file still uses up bandwidth and temporary disk space before it's rejected. A reverse proxy limit like Caddy's `request_body max_size` stops it at the door.

### Don't edit the data folders

Manage your entries from the web app, not by editing the files directly.

- **Don't rename or move files in `data/uploads`.** Pneuma finds files by their ID. A renamed or moved file can't be downloaded and won't be cleaned up.
- **Don't edit the database.** A bad edit can lock you out or make entries disappear.

### Disclaimer

You are responsible for what you upload and share with Pneuma.

## License

[MIT](LICENSE)
