# Job Copilot

Your own job-search assistant. Twice a day, or whenever you press **Run now**, Claude:

1. **finds** new job postings on LinkedIn, Indeed, Bayt, GulfTalent, NaukriGulf and company career pages,
2. **scores** each one against your CV, skipping jobs you can't legally take,
3. **tailors** your CV and a cover letter for the best matches, without inventing anything,

and puts everything in a dashboard on your computer. You review each application, Claude fills in
the employer's form in Chrome, and **you press submit**.

Everything runs on your own computer. Your CVs and answers never go into this code repository.

---

## What you need

| | What | Cost |
|---|---|---|
| 💻 | A Mac (macOS 13 or newer) or a Windows 10/11 PC, with about 5 GB free | |
| 🐳 | **Docker Desktop**: runs the dashboard and Resume Matcher | Free for personal use |
| 🤖 | A **Claude** Pro or Max plan, the **Claude desktop app** and **Claude Code** | Your Claude plan |
| 🕷️ | An **Apify** account: searches LinkedIn and the job boards | Free plan, then about $3–8 a month |
| 🔥 | A **Firecrawl** account: reads company career pages | Free plan is enough to start |

Plan about **30 minutes** for the first setup. You only do it once per computer.

---

## Setup on a Mac, step by step

*On Windows? Skip to [Setup on Windows](#setup-on-windows-step-by-step).*

> **Terminal** is an app on every Mac. Open it with ⌘ Space, type `Terminal`, press Enter.
> When this guide shows a grey box, copy it, paste it into Terminal and press Enter.

### Step 1: Install Docker Desktop

1. Download it from <https://www.docker.com/products/docker-desktop/> (choose *Apple Silicon* or *Intel* to match your Mac; check under  → About This Mac).
2. Open the downloaded file and drag Docker into Applications.
3. Open Docker from Applications and accept the terms. Wait until the whale icon in the top menu bar stops moving.

### Step 2: Get the code

Download Job Copilot into your Documents folder:

```bash
cd ~/Documents && git clone https://github.com/danntata/job-copilot.git
```

> If macOS asks to install "command line developer tools", choose **Install**, wait for it to
> finish, then run the line above again.

### Step 3: Choose where your data lives

```bash
cd ~/Documents/job-copilot && ./jc setup
```

Press Enter to use `Documents/Job-Copilot-Data`, or type another folder **inside your home folder**
(anything under `/Users/yourname/`). Your master CVs, tailored applications and backups will be kept there.

### Step 4: Install Claude

1. Install the **Claude desktop app** from <https://claude.ai/download> and sign in.
2. Install **Claude Code** (this is what runs your job searches in the background):

   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```

3. Sign in to Claude Code once. Type `claude`, follow the sign-in, then type `/exit`:

   ```bash
   claude
   ```

### Step 5: Connect Apify and Firecrawl to Claude

1. Create free accounts at <https://apify.com> and <https://firecrawl.dev>.
2. In the Claude app, open **Settings → Connectors**, find **Apify** and choose **Connect**, then do the same for **Firecrawl**.
   Sign in when asked. Claude Code picks these up automatically.
3. Optional: [API Anything](https://github.com/goodnight000/api-anything) lets Claude read company careers
   sites that aren't on a common job system (Oracle, SuccessFactors, Workday, a company's own site) faster and
   with fewer tokens. It needs Node.js 22.13 or newer. Add it pinned to one version, with the shared catalog off:

   ```
   claude mcp add --scope user api-anything -e API_ANYTHING_LOCAL_ONLY=1 -- npx -y api-anything@0.6.1 mcp
   ```

   Change the version only after reading what changed. Job Copilot works without it.

### Step 6: Start Job Copilot

In Finder, open the `job-copilot` folder and **double-click `Start Job Copilot`**.

> The first time, macOS may say it can't verify the file. Right-click it, choose **Open**, then **Open** again.
> The first start downloads about 2 GB and takes a few minutes. Later starts take seconds.

Your browser opens the dashboard at <http://localhost:3200>.

### Step 7: Connect Claude to Job Copilot

```bash
cd ~/Documents/job-copilot && ./jc connect-claude
```

Then quit the Claude app completely (⌘ Q) and open it again.

### Step 8: Fill in Get started

The dashboard's **Get started** page lists what's left:

1. **Your name** (Settings): used in file names like *Your Name – CV – Company – Role.pdf*.
2. **Master CVs**: upload your CV(s) as Word or PDF. You can have different versions, for example one for engineering roles and one for leadership roles, and say which searches each is for.
3. **Searches**: add the job titles you want, then the places you'd work and how (on-site, hybrid, remote). Presets like *Gulf (remote)* add several countries at once.
4. **Where you can legally work** (Settings).
5. **Answer bank**: the questions application forms ask (notice period, salary, visa status…). Answer once; Claude reuses them.

### Step 9: Your first run

Press **Run now** in the bar at the top. A run takes 10–30 minutes; the bar shows what Claude is
doing. Keep the computer awake until it finishes. New jobs appear in **Jobs**, and tailored
applications in **Review**.

---

## Setup on Windows, step by step

> **PowerShell** is built into Windows. Open it from the Start menu: type `PowerShell`, press Enter.
> When this guide shows a grey box, copy it, paste it into PowerShell (right-click pastes) and press Enter.

### Step 1: Install Docker Desktop

1. Download it from <https://www.docker.com/products/docker-desktop/> and run the installer. Keep **Use WSL 2** ticked.
2. Restart Windows if it asks.
3. Open Docker Desktop from the Start menu and accept the terms. Wait until it says **Engine running**.

### Step 2: Install Git and get the code

1. Install **Git for Windows** from <https://git-scm.com/download/win>. The default options are fine. (Claude Code needs it too.)
2. Close PowerShell, open a new one, and download Job Copilot into your Documents folder:

   ```powershell
   cd $HOME\Documents; git clone https://github.com/danntata/job-copilot.git
   ```

### Step 3: Choose where your data lives

```powershell
cd $HOME\Documents\job-copilot; powershell -ExecutionPolicy Bypass -File .\jc.ps1 setup
```

Press Enter to use `Documents\Job-Copilot-Data`, or type another folder.

### Step 4: Install Python and Claude

1. Install **Python** from <https://www.python.org/downloads/>. On the first installer screen, tick
   **Add python.exe to PATH**. (The Run now button and restoring backups use it.)
2. Install the **Claude desktop app** from <https://claude.ai/download> and sign in.
3. Install **Claude Code**:

   ```powershell
   irm https://claude.ai/install.ps1 | iex
   ```

4. Close PowerShell, open a new one, then sign in to Claude Code once. Type `claude`, follow the sign-in, then type `/exit`:

   ```powershell
   claude
   ```

### Step 5: Connect Apify and Firecrawl to Claude

Same as on a Mac: create free accounts at <https://apify.com> and <https://firecrawl.dev>, then in the
Claude app open **Settings → Connectors** and **Connect** both.

### Step 6: Start Job Copilot

In File Explorer, open `Documents\job-copilot` and **double-click `Start Job Copilot.bat`**.

> If Windows shows *Windows protected your PC*, choose **More info → Run anyway**.
> The first start downloads about 2 GB and takes a few minutes.

### Step 7: Connect Claude to Job Copilot

```powershell
cd $HOME\Documents\job-copilot; powershell -ExecutionPolicy Bypass -File .\jc.ps1 connect-claude
```

Then quit the Claude app completely (right-click its icon by the clock, **Quit**) and open it again.

### Steps 8 and 9

Exactly as on a Mac: fill in **Get started**, then press **Run now**.

### Windows commands

Everywhere this guide says `./jc something`, on Windows run this in the `job-copilot` folder instead:

```powershell
powershell -ExecutionPolicy Bypass -File .\jc.ps1 something
```

---

## Everyday use

1. Double-click **Start Job Copilot** (`Start Job Copilot.bat` on Windows).
2. If the bar says *It's been a while: run now?*, press **Run now**.
3. To tailor more jobs, press **Tailor this** on any of them in **Jobs**. Claude starts straight away, without a
   full run. To collect several first, untick *Tailor as soon as I queue a job* in Settings, then press **Tailor queue**.
   Tailored CVs are copies of your master Word file, saved as PDF and Word.
   To search a site that isn't built in, add it in **Searches → Job boards**.
   To follow particular companies, paste them into **Searches → Employer watchlist**, one per line (a
   name or a web address). Companies on Ashby, Greenhouse, Lever, Workable or SmartRecruiters are read
   by the app straight away; for a name it finds the board and asks you to confirm it. Every other
   careers page is read by Claude on the next run.
4. Open **Review**. Each application shows the posting on the left and, on the right, the tailored CV,
   the cover letter and the employer's own application questions, pre-filled. Answers marked *check this*
   were drafted by Claude. Change anything you like: your answers are saved to the answer bank for next
   time (consent ticks aren't). Or write **Notes to Claude** and **Re-tailor**.
5. Press **Approve and submit** (or **Approve** several, then **Submit all approved**). Job Copilot
   submits exactly what you approved, in a hidden browser on this computer, one application at a time,
   and saves the employer's confirmation in the job's folder. If a form needs you (a CAPTCHA, a sign-in,
   a question you didn't see, an error) it opens the form, filled in, in a window for you to finish;
   press submit there, then **I submitted it**. Forms on other sites (Workday, Oracle, a company's own
   site) get **Prepare**: the form opens filled in as far as possible for you to finish.
   That window is your installed Chrome (or Edge) with its own Job Copilot profile, kept in
   `copilot-data/browser-profile`. Sign in to a careers portal there once and it stays signed in for next
   time; each job opens as a new tab. It isn't your everyday Chrome profile (Chrome won't let automation
   use that one), and the profile is never backed up or put in git.
   This needs Playwright on this computer, once:

   ```
   python -m pip install --user playwright
   python -m playwright install chromium
   ```

   It never creates accounts, types passwords or solves CAPTCHAs, and an application that might already
   have gone through is never sent again: it says *Check your email*.
6. Use **Tracker** to follow up. Cards turn amber when a follow-up is due.
7. When you're done, double-click **Stop Job Copilot** (`.bat` on Windows).

**Automatic runs:** in Settings → Runs, tick *Also run automatically* and choose times. They only
happen while the computer is on and Job Copilot is started.

---

## Backups and moving to another computer

- **Back up:** Settings → *Back up now*. The file lands in your data folder under `copilot-data/backups`.
  It holds everything: jobs, answers, settings, master CVs, applications and Resume Matcher's data.
- **Move to a new computer:** do Setup steps 1–7 on the new computer, copy the backup file across,
  then in Settings choose *Restore from a file…*. Or in Terminal:

  ```bash
  cd ~/Documents/job-copilot && ./jc restore ~/Downloads/job-copilot-backup-2026-01-31-0900.zip
  ```

A restore replaces what's there, but keeps a copy of the previous database first.

---

## Updating

```bash
cd ~/Documents/job-copilot && ./jc update
```

---

## When something goes wrong

| What you see | What to do |
|---|---|
| "Docker isn't installed" or "Docker didn't start" | Open Docker Desktop (Applications on a Mac, Start menu on Windows), wait until it's running, try again. |
| The dashboard page won't load | Double-click **Start Job Copilot** again. Still stuck? Run `./jc logs` and look at the last lines. |
| The bar says *Run now needs the helper* | Start Job Copilot with the **Start** launcher or `./jc start`, not only Docker. On Windows, make sure Python is installed with *Add to PATH* ticked. |
| The bar says *Run now needs Claude Code* | Do Setup step 4.2 and 4.3. |
| A run stops early | Settings → Runs → click the run to read its log. Often an Apify or Firecrawl connector needs reconnecting (Setup step 5). |
| Claude says it can't see Job Copilot | Run `./jc connect-claude`, then quit (⌘ Q) and reopen the Claude app. |
| "Port is already allocated" | Something else uses port 3200 or 3100. Change `JC_PORT` or `RM_PORT` in the `.env` file and start again. |
| Master CVs or applications look empty inside Resume Matcher | On a Mac with Colima, your data folder must be inside your home folder. Move it, update `JC_DATA_DIR` in `.env`, and start again. |
| A master CV stays *Waiting for import* | It's imported during the next run. Press **Run now**. |

All commands: run `./jc` on its own in the `job-copilot` folder.

---

## What it costs

- **Claude:** included in your Pro or Max plan.
- **Apify:** about $0.10–$2 per 1,000 jobs found. Twice-daily runs usually cost $3–8 a month. The free plan's monthly credit covers light use.
- **Firecrawl:** the free plan covers checking a few dozen career pages.

## Privacy

- The dashboard and Resume Matcher only accept connections from your own computer.
- Your data folder never goes into git (see `.gitignore`).
- Leaves your computer: search terms to Apify and Firecrawl; job descriptions and your CV text to
  Claude while scoring and tailoring; each application to the employer when **you** submit it.

---

## For developers

```
job-copilot/
├── jc / jc.ps1              control script for Mac / Windows (setup, start, stop, backup, restore, update…)
├── docker-compose.yml        dashboard + Resume Matcher
├── Dockerfile                the dashboard image
├── RUN.md                    the playbook Claude follows on every run
├── copilot/
│   ├── web.py                dashboard API (FastAPI) and static files
│   ├── mcp_server.py         Claude's connector (MCP over stdio, via docker exec)
│   ├── db.py                 SQLite schema, migrations, data folder layout
│   ├── backup.py             backup and restore (standard library only)
│   ├── call.py               call connector tools from a shell
│   └── static/               the dashboard page (plain HTML, CSS, JS)
├── helper/helper.py          runs on your computer (Mac or Windows): Run now, schedule, restore
└── tools/fix_sections.py     one-off fix for list sections in Resume Matcher CVs
```

Data folder (`JC_DATA_DIR` in `.env`): `copilot-data/` (database, logs, backups), `masters/`,
`applications/`. Resume Matcher keeps its own data in the Docker volume `resume-data`.

Rules Claude follows are in [RUN.md](RUN.md): never invent facts, keep every master-CV bullet,
never submit an application.
