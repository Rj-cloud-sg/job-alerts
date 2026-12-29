# Job Alerts

Every hour, this finds early-career software jobs, reads their descriptions,
scores them against my resume, and sends new matches to Discord. Michigan comes
first, but strong jobs elsewhere still come through.

## Files

| File | What it does |
|---|---|
| `config.json` | Everything to tune: employers, areas, skills, limits |
| `sources.py` | Gets jobs from public lists and employers' career sites |
| `places.py` | Works out which area a job is in |
| `scoring.py` | Scores a job out of 100 and explains why |
| `job_alerts.py` | Removes duplicates, writes messages, sends them |
| `seen.json` | What was already sent (managed by the script) |

## Commands

    python job_alerts.py --check-sources   # is every site working?
    python job_alerts.py --dry-run         # what would be sent, grouped by channel
    pip install pytest && pytest

## The score

Title 20, duties 10, experience 20, skills 25, location 25. Required skills count
four times as much as preferred ones. With no description to read, the score is out
of 65 and marked preliminary: only the title and location were judged.

It is a sorting aid, not a verdict. It reads text with rules, so check the posting.

## Channels

| Channel | What goes there | GitHub secret |
|---|---|---|
| apply-now | Strong match, 0-1 years, nothing ruling me out | `DISCORD_WEBHOOK_APPLY_NOW` |
| new-grad-2027 | The posting itself mentions 2027 grads or a 2027 start | `DISCORD_WEBHOOK_NEW_GRAD` |
| job-alerts | Everything else worth a look | `DISCORD_WEBHOOK_URL` |

Each job goes to one channel, and apply-now wins. A channel without a secret falls
back to job-alerts. Cutoffs are `apply_now_percent` in `config.json`.

If a site doesn't answer, the job waits for up to `retries_before_sending` later
runs before it is sent unchecked. Strong Michigan matches never wait.

## Is the job real?

Before sending, the script asks the employer's own system whether the job is open,
and drops it if not. Links to job boards such as Indeed are never sent. When a site
can't be checked, the alert says "Not confirmed open". No real employer asks for
money, gift cards or bank details to apply.

## Finding employers

`employers` in `config.json` lists sites it always checks. It also finds more by
itself: any company that has listed a Michigan job in the public lists and uses
Greenhouse, Lever, Ashby or SmartRecruiters.

## Tuning (`config.json`)

- Fewer or more alerts from an area: raise or lower its `min_percent`.
- Add an employer: copy a line in `employers` and change the name and link.
- New skill on the resume: add it to `my_skills`, spelled as in `scoring.py`.

## Limits

- Most Workday career sites (GM, Rocket, Auto-Owners, Ally, Stryker, Meijer and
  others) refuse scripts, so their jobs only appear if the public lists have them.
  Use the email alerts on their own career sites. Same for Stellantis, UWM, Amway,
  State of Michigan, Michigan Medicine, Accident Fund, Siemens and Tyler.
- If a site says "too many requests", the script stops asking it for that run.
- If a career site changes, that source fails and the rest keep working.
- GitHub can start hourly runs late.
