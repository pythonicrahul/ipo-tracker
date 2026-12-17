# IPO tracker

A web app that watches Indian mainboard IPOs (no SME), researches each one, and tells you the next step.
It only advises. It never places a bid.

![CI](https://github.com/pythonicrahul/ipo-tracker/actions/workflows/ci.yml/badge.svg)

> A personal tool, not investment advice. Grey market prices are unofficial, and every estimate here can be wrong.

## Run it on your computer

```
cp .env.example .env
docker compose up -d --build
```

Open http://localhost:8080/app/. Without a password it can only be opened from that computer.

## How it works

| Part | Job |
|---|---|
| `web` | Caddy: the landing page at `/` (`frontend/site`), the React app at `/app/`, and HTTPS |
| `api` | FastAPI |
| `beat` | Every minute, asks which jobs are due |
| `worker-fast` | NSE bids, grey market prices, alerts |
| `worker-slow` | His videos and headlines, so they never delay an alert |
| `mongo`, `redis` | Data, and the job queue |

### How it decides

Fixed rules, in this order, on the last day:

1. No live NSE data: no advice.
2. Anant Ladha is negative on it: skip.
3. QIB at 20x, big HNI at 20x **and** grey market at 25%: one big HNI bid of just over Rs 10 lakh.
4. QIB at 5x, or grey market at 25%: one retail lot of about Rs 15,000.
5. Otherwise skip. In the 2022 to 2026 data, retail bids lost money on average when QIB ended under 5x.

**One big HNI bid at a time.** If that money is blocked in another IPO, or a better one closes the same day, the suggestion becomes
retail. If a retail bid is in and the IPO passes later, you are told to cancel it and bid in big HNI. All limits are in Settings.

### AI, for his videos only

AI answers one question: does he like this IPO, and why? It can stop a bid (if he is negative) but never start one, and your own
choice beats it. It is optional and free: put a key in `.env` and it starts.

| Key | What it does |
|---|---|
| `GEMINI_API_KEY` | Listens to the YouTube video from its link. Works on a server |
| `GROQ_API_KEY` | Reads the captions. Backs up Gemini, but has nothing to read where YouTube refuses captions |

Claude and OpenRouter also work if you pick them in Settings. They cost money, so they are never used automatically.

## Alerts

His video is out, IPOs opened today, your demand rule crossing, the last-day decision, allotment and listing reminders, and
the result. Each is sent once and kept under **Alerts**.

**Every night at 10 PM** (change it in Settings) you get an update on the open IPOs he has covered: demand against yesterday, the grey market,
and how much money to keep ready, including when closing dates overlap.

**Phone:** open **Phone** in the app and follow the steps. It uses [ntfy](https://ntfy.sh), an open-source app for Android and
iPhone. The topic name is random and works like a password. Messages never include your holdings. You can point it at your
own ntfy server, best run somewhere other than this app.

**If the app goes offline:** warnings wait on the ntfy server for each closing day, and the app cancels them when it does its
job. One comes 20 minutes before the decision, one 12 minutes after it if no decision reached you, and one 25 minutes before
your bank's cut-off if demand was still short. ntfy holds messages for at most 3 days.

**Email** is optional: fill in the Gmail lines in `.env`.

## Limits

- Odds assume everyone bids the category minimum. Against three published 2026 notices they were within 10%, slightly low.
- The track record uses final demand. At 2:30 PM bidding is unfinished, so some good IPOs first show Wait or Skip.
- Key moments are found by keyword in automatic captions. They show where he speaks, not what he concludes.
- YouTube refuses captions to many cloud servers. Videos are still found and linked there, but without key moments.
- Old grey market prices are not available, so the 25% limit could not be tested on past IPOs.

## Put it on a server

Any small Linux server with Docker works. It needs about 1 GB of memory. Check first that NSE answers from there, as it blocks some
cloud providers.

```
git clone https://github.com/pythonicrahul/ipo-tracker && cd ipo-tracker
cp .env.example .env && chmod 600 .env
```

Set these in `.env`:

| Setting | Value |
|---|---|
| `APP_HOST` | The host name that points at the server |
| `APP_PASSWORD` | At least 12 characters. The app will not start without it. Changing it signs out every device |
| `SESSION_SECRET` | Output of `openssl rand -hex 32` |
| `COMPOSE_FILE` | `docker-compose.yml:docker-compose.prod.yml` |

Open ports 80 and 443, then run `docker compose up -d --build`. The HTTPS certificate is automatic.

**Login:** one password, a signed cookie that lasts 30 days, and a 15-minute block after 5 wrong tries from one address.

**Cloudflare Access instead of open ports:** this needs a domain managed by Cloudflare. In Zero Trust, create a tunnel whose public
host name points to `http://web:8080`, and an Access application that allows your email. Then set `APP_HOST` to that name,
`CLOUDFLARE_TUNNEL_TOKEN`, `COMPOSE_PROFILES=cloudflare` and `COMPOSE_FILE=docker-compose.yml`, and close ports 80 and 443.

### Automatic deploys

Every push to `main` is tested, built for ARM, pushed to GitHub's registry and deployed. If the new version is not healthy, the server
goes back to the previous one. The deploy key can only run `deploy/deploy.sh`, and only for commits on `main`. To use it in a fork, set
the variable `DEPLOY_ENABLED=true` and the secrets `DEPLOY_HOST`, `DEPLOY_KEY` and `DEPLOY_KNOWN_HOSTS`, and add this to the server's
`~/.ssh/authorized_keys`:

```
restrict,command="/home/ubuntu/ipo-tracker/deploy/deploy.sh" ssh-ed25519 AAAA...
```

**AI keys** live in GitHub too: set the secrets `GEMINI_API_KEY` and `GROQ_API_KEY`, then use **Run workflow** on the Actions page. The
deploy copies them into the server's `.env`. The value `unset` leaves the server alone, and `remove` clears the key.

## Maintenance

```
(cd backend && uv run pytest)                         # tests
docker compose logs -f worker-fast worker-slow        # logs
deploy/backup.sh                                      # copy the database to backups/
docker compose exec -T mongo mongorestore --archive --gzip --drop < backups/ipo-DATE.gz    # restore
docker compose down                                   # stop, keeping data
```

`docker compose down -v` deletes your data.
