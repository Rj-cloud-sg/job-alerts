# Job Alerts

Checks public new-grad job feeds every hour, scores each posting for my
locations and skills, and sends new matches to Discord.

## Setup

1. **Make a Discord webhook.** In a server you own: Server Settings >
   Integrations > Webhooks > New Webhook > Copy Webhook URL. Install Discord on
   your phone and set that channel to notify on all messages.
2. **Create a public GitHub repo** and push this folder, including `.github`.
3. **Save the webhook as a secret.** Repo Settings > Secrets and variables >
   Actions > New repository secret. Name it `DISCORD_WEBHOOK_URL`.
   Never put the URL in a file: anyone who has it can post to your channel.
4. **Test it.** Actions tab > Job alerts > Run workflow.

The first few runs send a backlog, up to 15 jobs each. After that you only get
new ones.

## Run it locally

    python job_alerts.py --dry-run
    pip install pytest && pytest

## Tuning (`config.json`)

- Too many alerts: raise `min_score`. Too few: lower it.
- `location_tiers`: points per area. Detroit is highest.
- `title_points`: which job titles count, and how much.
- `exclude_title`: titles that are always skipped.

## Limits

- It only sees jobs in the two feeds, which are thin for Michigan. Keep
  LinkedIn, Indeed and Handshake alerts on for Detroit.
- GitHub can start scheduled runs late, and it pauses schedules in public repos
  after 60 days without repo activity.
- A listing can close before the feed notices.
