# Nitwitch

Django site for writing, pics, and movienights, laid out on a fixed grid-paper theme.

## Running locally

```powershell
python manage.py runserver
```

Set `DJANGO_DEVELOPMENT=1` (in `.env` or the environment) to run in dev mode.
See `.env.example` for all settings, including the SSH tunnel used to reach the
server's Postgres from another machine.

## Movienights database

The **movienights** section uses the Discord movie-night bot database. It uses
the same host/port as Nitwitch (including the SSH tunnel when enabled), but a
**different database name/user/password**:

```
MOVIENIGHT_DB_NAME=...
MOVIENIGHT_DB_USER=...
MOVIENIGHT_DB_PASSWORD=...
```

Models are **unmanaged** (`managed = False`). Do **not** run
`python manage.py migrate` expecting it to create or alter that schema — Django
is blocked from migrating the `movienight` database alias. Browse at
`/movienights/`.

Write actions (suggest, remove, endorse, rate, review, transfer, …) live in
`movienights/actions.py` and mirror melonbot Core rules. The DB role therefore
needs **SELECT** plus **INSERT/UPDATE/DELETE** on `movies`, `ratings`,
`endorsements`, and `reviews`, and **INSERT/UPDATE** on `users` / `guilds` for
OAuth display-name upserts. Read helpers for browse/stats live in
`movienights/queries.py`; temporary JSON verify routes are under
`/movienights/<guild_id>/api/<kind>/`.

### Display names (bot-owned cache)

Snowflake ids alone are hard to read. The site expects optional cache columns
that the **Discord bot** maintains (Nitwitch only reads them):

```sql
ALTER TABLE guilds
  ADD COLUMN IF NOT EXISTS name VARCHAR(128),
  ADD COLUMN IF NOT EXISTS icon_url TEXT,
  ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP;

ALTER TABLE users
  ADD COLUMN IF NOT EXISTS username VARCHAR(64),
  ADD COLUMN IF NOT EXISTS global_name VARCHAR(64),
  ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP;
```

Run these on the movienight database (bot owns the schema). Prefer the
melonbot migration script (idempotent):

```text
# from the melonbot repo, with PSQL_CREDENTIALS pointed at the target DB
python migrations/migration_2026_07_18_display_names.py
```

See melonbot `migrations/README.md` for the full sync hooks and the
dev → test → prod runbook.

**How names get populated (bot):**

- Automatically on movie commands via `get_user_id` / `get_guild_id` upserts.
- Automatically on guild join/update and user/member rename events.
- One-shot backfill: bot owner runs `!sync_names` after migrate (no nightly job).

Display rule on the site: `global_name` → `username` → truncated id.

### Viewer context (Discord OAuth, not site login)

The Movienights landing page shows only title/description and **Verify with
Discord** until OAuth succeeds. After verify, it lists **your** Discord servers
that already exist in the melonbot DB (OAuth `identify guilds`, intersected with
`guilds` rows). Deep links to a guild hub/movies require that membership.

That is not Nitwitch email/password login. Rating, reviewing, endorsing, and
other movie actions are available on the site once verified (same rules as
melonbot).

Register a Discord Application → OAuth2 and set:

```
DISCORD_CLIENT_ID=...
DISCORD_CLIENT_SECRET=...
```

Register **both** redirect URIs on the same Discord app:

- `http://127.0.0.1:8000/movienights/oauth/discord/callback/` (dev)
- `https://nitwitch.com/movienights/oauth/discord/callback/` (prod)

`DISCORD_OAUTH_REDIRECT_URI` defaults from `DJANGO_DEVELOPMENT` (local vs
nitwitch.com). Override in `.env` only if you need a non-default host. Scopes:
`identify guilds`. Users who verified with `identify` only should Clear and
verify again so Discord prompts for the guilds permission.

On success Nitwitch upserts `users.username` / `global_name` (and refreshes
guild names when possible) if the movienight DB role allows writes. If the role
is read-only, the viewer still works when that Discord id already exists (e.g.
after melonbot use); guild membership still comes from the OAuth guild list.

## Users and admin

### The model

- The user model is `accounts.CustomUser` (extends Django's `AbstractUser`).
- Login is by **email** (via django-allauth); usernames aren't used to log in.
- There is exactly **one role bit: `is_staff`**, which the whole site treats as
  "admin". Superusers are implicitly staff, so they count as admins too. The gate
  lives in [`accounts/permissions.py`](accounts/permissions.py) (`is_admin` /
  `admin_required`) and is used both in views and, as `user.is_staff`, in templates.
- **Non-admins can't do anything** beyond browsing and IP-based commenting/voting.
  Creating, editing, and deleting articles/photo albums/adventures all require admin.

### Signup behavior

- **Dev** (`DJANGO_DEVELOPMENT=1`): signup creates an account with **no email
  confirmation**, and it's **automatically made admin** (see
  [`accounts/signals.py`](accounts/signals.py)). Frictionless local testing.
- **Prod**: signup sends a **confirmation email**. The user clicks the link to
  activate a **non-admin** account. They can't do anything until an admin
  promotes them.

### Creating the first admin

New prod signups are non-admin, so bootstrap the first admin from the shell:

```powershell
python manage.py createsuperuser
```

Enter an email and password. A superuser is also staff, so this account is an
admin and can log in and promote others.

### Promoting / demoting admins

Log in as an admin and go to **`/admin-controls/manage/`**. The Users table has
**Promote** / **Demote** buttons that flip `is_staff`. Guardrails:

- Superusers can't be demoted here (use `/admin/` if you really must).
- You can't demote yourself.

Django's built-in admin at `/admin/` also works for a superuser who prefers it.

## Email (prod)

In dev, email is printed to the console. In prod the site sends real mail over
SMTP via **Amazon SES**.

### Amazon SES setup

1. In the [AWS Console](https://console.aws.amazon.com/), open **Amazon SES**
   and pick a region (e.g. **US East (N. Virginia) / us-east-1**). Remember it —
   the SMTP hostname depends on it.
2. **Verify your domain** (recommended): SES → **Identities** → **Create
   identity** → Domain → `nitwitch.com`. Add the DNS records SES shows (DKIM
   CNAMEs; optionally DMARC/SPF) in Cloudflare, same idea as any provider.
   Wait until the identity status is **Verified**.
3. **Create SMTP credentials**: SES → **SMTP settings** → **Create SMTP
   credentials**. This creates an IAM user and shows an SMTP username +
   password once — save them. These are **not** your AWS root/access keys.
4. Put the following in `.env` **on the server** (prod):

   ```
   EMAIL_HOST=email-smtp.us-east-1.amazonaws.com
   EMAIL_PORT=587
   EMAIL_HOST_USER=<SES SMTP username>
   EMAIL_HOST_PASSWORD=<SES SMTP password>
   DEFAULT_FROM_EMAIL=no-reply@nitwitch.com
   ```

   If you used another region, change the host (examples:
   `email-smtp.us-west-2.amazonaws.com`, `email-smtp.eu-west-1.amazonaws.com`).
   `DEFAULT_FROM_EMAIL` must be on your verified domain.
5. **Sandbox vs production:** New SES accounts start in the **sandbox** — you
   can only send to addresses you have also verified. For real signups, request
   **production access** (SES → Account dashboard → Request production access).
   Approval is usually quick for a transactional signup site; say you only send
   account confirmation email, no marketing blasts.

Pricing is usage-based (pennies per thousand). No monthly minimum for SMTP at
typical hobby volume.

## Abuse protection (rate limits and bans)

Everything the public can write to goes through one mechanism, the `guard`
app:

- **`guard.ip.client_ip(request)`** is the only place that decides a visitor's
  IP. Behind nginx, `REMOTE_ADDR` is nginx itself, so on prod set
  `TRUSTED_CLIENT_IP_HEADER=X-Real-IP` in `.env`, and make sure the nginx site
  sets that header itself (`include proxy_params;` or
  `proxy_set_header X-Real-IP $remote_addr;`). Behind a Cloudflare proxy use
  `CF-Connecting-IP` instead. allauth's login/signup limits read the same
  setting. Until it is set, every visitor shares nginx's address: one ban or
  one busy commenter would affect everyone.
- **`@rate_limit('<scope>')`** counts hits in Postgres (`guard_ratebucket`,
  one atomic upsert per rate), so limits hold across gunicorn workers. It also
  refuses IPs in the ban list with 403. Over the limit it answers 429 with
  `Retry-After` (JSON for the vote endpoints).
- **Rates** live in one place, `DEFAULT_RATES` in
  [`guard/limits.py`](guard/limits.py): comments `5/10m,30/d` per IP, votes
  `60/h,300/d` per IP, movienights writes `30/m,500/d` per Discord user,
  Discord OAuth callbacks `20/10m` per IP. Override per scope with
  `GUARD_RATES` in settings; `GUARD_ENABLED = False` stops counting (bans
  still apply).
- **`/admin-controls/manage/`** lists the counters that went over their limit
  in the last 24 hours, with a Ban IP button.

Polls and scheduling are readable by anyone, but creating, voting, editing
and deleting there now need an admin.

### Deploying it

```bash
python manage.py migrate            # creates guard_ratebucket
python manage.py createcachetable   # allauth's limits use the database cache
```

Clear old counters once a day (cron or a systemd timer):

```bash
python manage.py guard_cleanup      # keeps the last 3 days
```

### nginx: the outer layer

The app-level limits are per action. A coarse per-IP request limit in nginx
keeps floods off gunicorn entirely. Something like this, in `http {}`:

```nginx
limit_req_zone $binary_remote_addr zone=nitwitch_all:10m rate=10r/s;
limit_req_zone $binary_remote_addr zone=nitwitch_post:10m rate=1r/s;
```

and in the site's `location /`:

```nginx
limit_req zone=nitwitch_all burst=40 nodelay;
limit_req_status 429;
client_max_body_size 20m;
```

(Add `limit_req zone=nitwitch_post burst=10 nodelay;` in a location that only
matches write endpoints, if you want POSTs held tighter.)

## Rare words browser (`/rarewords/`)

The `wordbrowser` app shows the rare words, phrases and old meanings in each
book of a library built offline by the `rarewords` package (a private repo,
MelonFaceDOOM/rarewords). The site only reads the library, as a **release**:
a folder holding `manifest.json` (format, name, each file with its size and
sha256), an `index.sqlite`, and the books' text in parts of 4,000 books
(`text-0001.sqlite`, ...). The package's `rarewords release` command makes
one. A release is replaced as a whole when books are added. Nothing about it
is in Postgres.

- Pages:
  - `/rarewords/`: the library's numbers, a word finder and a book finder (suggestions as you type, from `api/suggest/`), a word of the day, and short lists to explore.
  - `words/periods/`, `words/changed/` (and `words/changed/new/`), `books/classics/`, `books/authors/`: words typical of a period, lost and new words, and the words that mark a classic or a writer. They come from the release's `explore.sqlite`; without it these pages are 404 and the landing page leaves the sections out. The classics and writers shown are listed in `wordbrowser/explore.py`.
  - `about/progress/`: how far the books have been checked, by source.
  - `/rarewords/words/`: every headword, phrase and old meaning, searched and paged on the server.
  - `/rarewords/books/`: every book.
  - `/rarewords/<book>/` and `/rarewords/word/<word>/`: one book, one word.
- **Book addresses** come from the release (`books.key`): fixed per work, never reused, and never one of the site's own names (`words`, `books`, `credits`, `word`, `api`, and a few kept for later). A second copy's address, and a book's internal name, redirect to the work.
- **Nothing adds up the library at run time.**
  - Totals, orders and per-word figures come from tables the release was made with, through the package's read-only `Reader`.
  - Every list is read one page at a time, including a book's lists: the book page asks the API for 50 entries at a time, already filtered by the rarity setting and in reading order.
  - The Words and Books pages stop at page 200; past that a search narrows the list.
  - A word page reads at most the 300 books that use the word most. Its figures and timeline cover every book.
  - The word of the day is chosen by date, so everyone sees the same word all day.
- `RAREWORDS_LIBRARY` (in `.env`; default `/mnt/md0/rarewords/library.sqlite`)
  is the release folder the site reads. On the server it is a symlink to
  `releases/<name>/` beside it.
- **Read-only.** Each worker thread keeps one `Reader` per release. It opens every file read-only and immutable, writes nothing, and refuses any release format but 2, which the site then answers with a 503.
- **Speed:** `manage.py rarewords_bench [release folder] [--runs N] [--strict]` times every kind of page, cold and warm, against the budgets in the scaling plan:
  - a page under 100 ms;
  - an API call under 50 ms;
  - a fresh worker's first page under 1 s;
  - a page's HTML under 100 KB.
  It writes nothing to the site's database. Run it against a new library before installing it.
- If the release or the package is missing, `/rarewords/` answers 503 and the
  rest of the site is unaffected. The package must be recent enough to have
  `rarewords.reader` (rarewords commit 0098622 or later).
- Every cache (in-process pages, the 7-day browser cache on the JSON API, the
  ETags) is keyed on the release's identity, so installing a new library needs
  no restart and no cache clearing.
- The JSON endpoints share the `rarewords_api` rate (`600/10m,3000/d` per IP).
- The site's copy of the credits is `/rarewords/credits/`. The library's
  `LICENSING.md` says what each source requires; keep the two in step.

### Installing the package on the server (once)

`rarewords` needs Python 3.11 or newer, so the site's venv must be on 3.12
first (see "Python 3.12 on the server" below). Then, with a GitHub deploy key
or token that can read the private repo:

```bash
cd ~ && git clone https://github.com/MelonFaceDOOM/rarewords.git
~/nitwitch/venv/bin/pip install ~/rarewords      # lxml, syntok, wordfreq, nltk
```

It is not in `requirements.txt` because pip could not fetch a private repo
there. Update it with `git -C ~/rarewords pull` and the same `pip install`.
The NLTK WordNet data is only needed to build libraries, not to read them.

### Adding books: a release folder

A large library reaches the server as a release folder, which the rarewords
project makes where it builds the library (`rarewords release <folder>`).
Publish it from this repo's checkout on the PC:

```powershell
python tools/publish_rarewords.py D:/code/new_words/data/releases/2027-01-15 --commit 10b9b7e --library /home/melon/rarewords-library/current --warm-url https://<site>/rarewords/
```

Its steps:

1. **preflight**: reads the manifest and checks each local file is there at
   its size. It checks the site code can install release folders, and that
   `--library` is the site's own `RAREWORDS_LIBRARY`. Its folder must be new,
   empty or marked as a library folder (`.rarewords-releases`, made by the
   first upload), so a wrong path never gets written into. It reads which
   release is live and checks there is room on that disk.
2. **package**: as below (`git fetch`, fast-forward, `pip install`), but
   without the reload.
3. **upload**: sends each file into `releases/.<name>.upload/`, beside the
   live release. A file the live release already holds (same path and
   sha256) is hard-linked there on the server, not sent; text parts whose
   books didn't change are such files. Every other file goes as `.part`, is
   checked by sha256 on the server and renamed. The manifest goes last. An
   interrupted upload keeps what arrived.
4. **install**: `rarewords_install --move` checks every file and opens the
   release, then moves it into `releases/<name>/` and swaps the symlink.
   `previous`, beside it, now points at the release that was live. It doesn't
   copy anything or restart the site.
5. **reload**: HUPs gunicorn if the package changed, now that the release it
   needs is live.
6. **warm**: with `--warm-url`, it asks for the landing, Words and Books
   pages a few times, so each worker opens the new release.

Running it again for a release that's already live changes nothing. `--dry-run`
and `--check` work as below.

**Going back.** To make the previous release live again (nothing is sent, and the
package is left as it is):

```powershell
python tools/publish_rarewords.py --rollback --library /home/melon/rarewords-library/current --warm-url https://<site>/rarewords/
```

It runs `manage.py rarewords_install --rollback` on the server, which checks
that release again and swaps `current` and `previous`; running it twice goes
forward again. To go further back, run `rarewords_install` on the server with
an older folder under `releases/`. Three are kept: the live one, the previous one and the newest other (by when it arrived, not by name). Preflight lists any the install will remove, so `--check` shows every delete before a real run. The package isn't
rolled back: a newer package reads an older release of the same format, and
the rollback refuses a release the site can't open.

**The first release folder (once).** The site's current library is a file
behind `/mnt/md0/rarewords/library.sqlite`, which this code can no longer
read. Releases should also live on the NVMe disk, where SQLite reads are
much faster than on the RAID array. So the first time:

1. Set `RAREWORDS_LIBRARY=/home/melon/rarewords-library/current` in
   `~/nitwitch/.env`. Running workers keep the old path until they reload.
2. Pull the site code and run `collectstatic`. Don't reload gunicorn yet.
3. Run the publish command above with `--library /home/melon/rarewords-library/current`.
   It installs the package, creates the new folder and symlink, and only
   then reloads. The new workers read the new release, and the old ones never
   saw a library they couldn't read. With `--skip-package` (package already
   current), reload gunicorn yourself after the install.

Once it's live, the old `library-*.sqlite` files and `/mnt/md0/rarewords/releases/`
can be deleted.

### Adding books: a single library file

Build the library on the PC as usual, then publish it from this repo's
checkout on the PC with one command. Pass the rarewords commit it was built
with and the library's sha256 (the rarewords project gives both):

```powershell
python tools/publish_rarewords.py --commit f412349 --sha256 bfa28753402e0e3ae2b85cc30c7fa67b9e9d3b49e5bc6a291b248d4afb45b2ba
```

It reads the file at `D:/code/new_words/data/library.sqlite` (or the path
you give as the first argument), then runs these steps in this order. Each
step works with the old version of the others:

1. **preflight**: hashes the local file and stops if it doesn't match
   `--sha256`. Then checks that `~/nitwitch`, its venv, `~/rarewords` and
   the library folder exist on the server, and that the gunicorn master
   runs as the SSH user.
2. **package**: in `~/rarewords`, runs `git fetch` and a fast-forward to
   `--commit`. Then it runs `pip install` into the site venv and sends the
   gunicorn master `HUP`. gunicorn then starts new workers, which import
   the new package, and stops the old ones once their requests finish. The
   site stays up, and no sudo is needed because the master runs as
   `melon`. The step waits up to 60 seconds for every old worker to be
   replaced. This only works while the unit doesn't use `--preload`. It
   refuses a clone with local changes, or one that is ahead of the commit.
3. **upload**: `scp` to `~/rarewords-upload/` as a `.part` file. It
   compares the sha256 on the server with the local one, then renames the
   file into place.
4. **install**: runs `manage.py rarewords_install` on the uploaded file,
   which makes it into a release folder, checks that the symlink moved, and
   deletes the uploaded copy.

It stops at the first failure. Each step checks before it acts and skips
what is already done, so running it again continues from where it stopped:

- a package already installed at that commit is left alone (the commit is
  recorded in `venv/.rarewords-commit` once the reload succeeds);
- a library already uploaded with the right hash is not sent again. (Since
  the live library became a release folder, the tool can no longer tell that
  it is already live; a second run installs it again as a new release.)

Before a real run:

```powershell
python tools/publish_rarewords.py --commit f412349 --dry-run   # connects to nothing, prints every command
python tools/publish_rarewords.py --commit f412349 --check     # runs only read-only commands on the server
```

Other flags: `--skip-package` or `--skip-library` does one half only. `-v`
also prints the read-only commands. `--host` takes any ssh destination;
without it, the SSH target is `SSH_USER@SSH_HOST` (plus `SSH_PORT` and
`SSH_PKEY`) from `.env`, the same settings the DB tunnel uses. Server paths
have flags too (`--site`, `--venv`, `--clone`, `--library`, `--staging`,
`--service`); run with `--help`. The script uses only the standard library
and the `ssh`/`scp` on PATH. Tests: `python -m unittest discover -s tools -p "test_*.py"`.

By hand, the library half is:

```bash
scp data/library.sqlite server:~/library-new.sqlite          # from the PC
cd ~/nitwitch && venv/bin/python manage.py rarewords_install ~/library-new.sqlite
```

`rarewords_install` takes either a library file or a release folder:

- **A file** is made into a release with the package's own export, in
  `releases/<date-time>/` next to `RAREWORDS_LIBRARY`. That takes seconds for
  today's library; a library of tens of thousands of books is exported where
  it is built and sent as a folder.
- **A release folder** is copied to `releases/<its name>/`.

Every file is checked against the manifest's size and sha256, and the release
is opened the way the site will open it. On any failure the command leaves
nothing behind. Then it swaps the symlink atomically and keeps the last three
releases. To roll back, run it again with an older one:

```bash
venv/bin/python manage.py rarewords_install /mnt/md0/rarewords/releases/2026-12-01-101500
```

Library files installed before releases (`library-*.sqlite` beside the
symlink) are no longer read and can be deleted once a release is live.

The gunicorn user needs read access to the folder and files only. Never put
`books/`, `books_text/` or test libraries on the server.

### Search engines

- `/robots.txt` keeps crawlers out of `/rarewords/api/` and out of any
  `/rarewords/` address with a query (the lists' sorted, filtered and paged
  variants). It names the sitemap. It has no rules for the rest of the site.
  If nginx serves its own `robots.txt`, that one wins; merge them.
- `/rarewords/sitemap.xml` lists sitemap files of 10,000 addresses each:
  every book, rare word, phrase and old-meaning word page, read from the live
  release (cached a day).
- Every rare-words page names its plain address as canonical.

### Static files after a deploy

Outside dev mode, static files are served under hashed names
(`style.3f2a1c9b.css`; `ManifestStaticFilesStorage` in `settings.py`). A new
deploy therefore reaches every browser at once, with no hard reload.

Run `collectstatic` after **every** deploy, even one that changes no CSS or
JS: until it runs, every page fails with "Missing staticfiles manifest
entry".

```bash
venv/bin/python manage.py collectstatic --noinput
sudo systemctl restart gunicorn
```

Since a changed file gets a new name, nginx can let browsers keep static
files for a year. In the site's nginx config:

```nginx
location /static/ {
    alias /var/www/static/;
    expires 1y;
    add_header Cache-Control "public, immutable";
}
```

then `sudo nginx -t && sudo systemctl reload nginx`. Keep whatever `alias`
line is already there; only `expires` and `add_header` are new.

### Open items (later)

Decided or noticed while the first release folder (`scale-10`) was checked,
2026-12-15. None of these blocks a release.

- **Writers' names, left as they are (the owner's decision, 2026-12-15).**
  - Pairs of names that may be one writer are not merged. The rarewords repo lists 228 candidates in `data/same-writer-candidates.tsv`; agreed pairs would go in `rarewords/same_writer.tsv`.
  - 84 names (113 books) still show letters the catalogue lost ("??", "?_"), because no whole name fits them.
  - About 127 names keep a comma as their source has them.
  - A few names the reader could not parse sort first by author ("1st Baron Sir William…", "A-chʻeng").
  - Titles are filed without "The/A/An" only, not "Le" or "Der".
- **Authors page count.** `books/authors/` shows each writer's count of
  books from `author_marks` (books with text), but links to a title-or-author
  search that finds more (Mark Twain: 145 against 235). Show the search's count,
  or link to the writer's own books.
- **HathiTrust links.** Check the link formats on a few scan pages by hand.
- **Disk.** Move the library to `/mnt/md0` only if a release passes about
  70 GB or the NVMe disk has less than about 100 GB free.
- **Firefox back-forward cache.** `static/js/site.js` keeps rare words pages
  out of Firefox's back-forward cache, because Firefox 162 left parts of a
  long page blank after Back. Take it out once Firefox draws them whole.
- **A test that depends on the time of day.**
  `nitwitch.tests.TitleTests.test_article_shows_date_without_clock_time`
  fails when the UTC date differs from the local one.

## Python 3.12 on the server

Ubuntu 22.04 ships Python 3.10. `requirements.txt` works on both; `rarewords`
needs 3.12 (or 3.11).

```bash
sudo add-apt-repository ppa:deadsnakes/ppa
sudo apt update
sudo apt install python3.12 python3.12-venv python3.12-dev build-essential libpq-dev
```

Find the venv gunicorn uses (`ExecStart=` in `systemctl cat gunicorn`; below
assumed `~/nitwitch/venv`). A venv cannot be renamed (its scripts, gunicorn
included, carry its path), so set the old one aside and build the new one in
its place. The site is down for the few minutes `pip install` takes:

```bash
cd ~/nitwitch
sudo systemctl stop gunicorn
mv venv venv310
python3.12 -m venv venv
venv/bin/python -m pip install --upgrade pip wheel
venv/bin/python -m pip install -r requirements.txt
venv/bin/python manage.py check
sudo systemctl start gunicorn && systemctl status gunicorn --no-pager
```

To roll back: `sudo systemctl stop gunicorn`, `mv venv venv312-broken`,
`mv venv310 venv`, `sudo systemctl start gunicorn`. Once on 3.12, `asgiref`
and `django-allauth` can move up to 3.13.0 and 65.23.1 (pinned lower because
3.10 cannot run them).

## Dependencies

Install extras used by the tunnel and env loading:

```powershell
pip install sshtunnel python-dotenv
```
