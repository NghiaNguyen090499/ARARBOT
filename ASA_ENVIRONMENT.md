# ASA Environment

This repo can run `asa.arar.vn` as a separate Docker Compose project, isolated from the current `arar.vn` deployment.

## What Is Isolated

- Compose project name: `ararbot-asa`
- Public upstream port: `127.0.0.1:8001`
- PostgreSQL volume: `ararbot-asa_asa_postgres_data`
- Redis volume: `ararbot-asa_asa_redis_data`
- Media files: `deploy/asa/media`
- Static files: `deploy/asa/staticfiles`
- Runtime env file: `.env.asa`
- Nginx vhost: `deploy/nginx/asa.arar.vn.conf`

## First Deploy

```bash
cp env.asa.example .env.asa
python3 -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
mkdir -p deploy/asa/media deploy/asa/staticfiles
```

Edit `.env.asa`:

- set `DJANGO_SECRET_KEY`
- set `DB_PASSWORD`
- set ASA-specific API/webhook tokens
- set ASA-specific Facebook, Zalo, Flowise, and Google Sheets values if used

Start the isolated stack:

```bash
docker compose --env-file .env.asa -f docker-compose.asa.yml up -d --build
docker compose --env-file .env.asa -f docker-compose.asa.yml ps
curl -fsS http://127.0.0.1:8001/healthz/
```

To validate the Compose file against the example env without creating `.env.asa`:

```bash
ASA_ENV_FILE=env.asa.example docker compose --env-file env.asa.example -f docker-compose.asa.yml config
```

`RUN_MIGRATIONS=1` and `RUN_COLLECTSTATIC=1` are enabled in `env.asa.example` for the first deploy. After the first successful deploy, you can set them to `0` and run migrations deliberately during releases.

## Nginx

If the project lives somewhere other than `/var/www/chatdash`, update the `alias` paths in `deploy/nginx/asa.arar.vn.conf`.

```bash
sudo cp deploy/nginx/asa.arar.vn.conf /etc/nginx/sites-available/asa.arar.vn.conf
sudo ln -s /etc/nginx/sites-available/asa.arar.vn.conf /etc/nginx/sites-enabled/asa.arar.vn.conf
sudo nginx -t
sudo systemctl reload nginx
```

Then issue TLS:

```bash
sudo certbot --nginx -d asa.arar.vn
```

## DNS

Create an `A` record:

```text
asa.arar.vn -> <server-public-ip>
```

## Daily Commands

```bash
docker compose --env-file .env.asa -f docker-compose.asa.yml logs -f web
docker compose --env-file .env.asa -f docker-compose.asa.yml restart web celery celery-gsheet
docker compose --env-file .env.asa -f docker-compose.asa.yml pull
docker compose --env-file .env.asa -f docker-compose.asa.yml up -d --build
```

## Important

Use `--env-file .env.asa` every time. Without it, Docker Compose may read the default `.env` for `arar.vn`, which would break isolation.
