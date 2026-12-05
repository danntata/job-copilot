<div align="center">

# ✅ Job Copilot

### Your own AI job-search assistant. It finds the jobs, tailors your CV, fills in the forms.<br>You press submit.

![Claude](https://img.shields.io/badge/Powered%20by-Claude-d97757?style=for-the-badge)
![Docker](https://img.shields.io/badge/Runs%20on-Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![macOS | Windows](https://img.shields.io/badge/macOS%20%7C%20Windows-111?style=for-the-badge)
![Local first](https://img.shields.io/badge/Your%20data-stays%20local-0f766e?style=for-the-badge)

<img src="docs/screenshots/jobs.png" alt="Job Copilot: every job it found, ranked by fit" width="900">

</div>

---

## ✨ What it does

|     |     |
| --- | --- |
| 🔎 **Finds fresh jobs** | Searches LinkedIn, Indeed, Bayt, GulfTalent, NaukriGulf, company career pages and the companies you follow. Only postings from the last couple of days. |
| 🎯 **Scores every job** | Ranks each posting 0–100 against your CV, and skips the ones you can't legally take or don't want (say, on-site when you only work remotely). |
| ✍️ **Tailors your CV** | Builds a version of your CV and a cover letter for each strong match, as Word and PDF. It **never invents** experience, titles, dates or skills. |
| 📝 **Pre-fills the application** | Reads the employer's form and fills it in from your CV and your saved answers. Anything it drafted is marked *check this*. |
| 🙋 **You stay in charge** | Nothing is sent until you press **Approve and submit**. |
| 📋 **Tracks everything** | A board from *Saved* to *Offer*, with follow-up reminders. |

## 📸 A quick look

<table>
<tr>
<td width="50%"><b>Review every application before it goes</b><br><img src="docs/screenshots/review.png" alt="Review: the posting next to the tailored CV"></td>
<td width="50%"><b>The employer's form, already filled in</b><br><img src="docs/screenshots/review-form.png" alt="The application form, pre-filled, with drafted answers marked check this"></td>
</tr>
<tr>
<td width="50%"><b>Why each job scored the way it did</b><br><img src="docs/screenshots/job-details.png" alt="Job details with the fit score breakdown"></td>
<td width="50%"><b>Track every application</b><br><img src="docs/screenshots/tracker.png" alt="Tracker board from Saved to Offer"></td>
</tr>
</table>

<sub>Screenshots use made-up demo data.</sub>

## ⚙️ How it works

```
  🔎 Find  ──▶  🎯 Score  ──▶  ✍️ Tailor  ──▶  👀 You review  ──▶  ✅ You submit
```

Press **Run now**, or let it run on a schedule. Claude searches, scores and tailors in the background (a run takes
10–30 minutes). Then open **Review**, check each application, fix anything you like, and approve.

---

## 🚀 Get started

### What you need

| | | Cost |
|---|---|---|
| 💻 | A Mac (macOS 13+) or a Windows 10/11 PC with ~5 GB free | |
| 🐳 | [Docker Desktop](https://www.docker.com/products/docker-desktop/) | Free for personal use |
| 🤖 | A [Claude](https://claude.ai) Pro or Max plan, the [Claude desktop app](https://claude.ai/download) and Claude Code | Your plan |
| 🕷️ | An [Apify](https://apify.com) account (job boards) | Free tier, then ~$3–8/month |
| 🔥 | A [Firecrawl](https://firecrawl.dev) account (career pages) | Free tier is enough |

The first setup takes about **30 minutes**, once per computer.

### Install

<details open>
<summary><b>🍎 Mac</b></summary>

Open **Terminal** (⌘ Space → `Terminal`) and paste each line.

1. **Install Docker Desktop**, open it, and wait until the whale icon stops moving.
2. **Get the code and pick a data folder** (press Enter for the default):
   ```bash
   cd ~/Documents && git clone https://github.com/danntata/job-copilot.git && cd job-copilot && ./jc setup
   ```
3. **Install Claude Code** and sign in once (type `claude`, sign in, then `/exit`):
   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```
4. **Connect Apify and Firecrawl**: in the Claude app, go to **Settings → Connectors** and **Connect** each one.
5. **Start it**: double-click **`Start Job Copilot`** in the `job-copilot` folder. The dashboard opens at <http://localhost:3200>.
   <br><sub>The first start downloads ~2 GB. If macOS can't verify the file: right-click → **Open** → **Open**.</sub>
6. **Connect Claude to it**, then quit (⌘ Q) and reopen the Claude app:
   ```bash
   ./jc connect-claude
   ```

</details>

<details>
<summary><b>🪟 Windows</b></summary>

Open **PowerShell** from the Start menu and paste each line.

1. **Install Docker Desktop** (keep *Use WSL 2* ticked), open it, and wait for *Engine running*.
2. **Install [Git](https://git-scm.com/download/win) and [Python](https://www.python.org/downloads/)** (tick *Add python.exe to PATH*), then open a new PowerShell.
3. **Get the code and pick a data folder** (press Enter for the default):
   ```powershell
   cd $HOME\Documents; git clone https://github.com/danntata/job-copilot.git; cd job-copilot; powershell -ExecutionPolicy Bypass -File .\jc.ps1 setup
   ```
4. **Install Claude Code**, open a new PowerShell, and sign in once (type `claude`, sign in, then `/exit`):
   ```powershell
   irm https://claude.ai/install.ps1 | iex
   ```
5. **Connect Apify and Firecrawl**: in the Claude app, go to **Settings → Connectors** and **Connect** each one.
6. **Start it**: double-click **`Start Job Copilot.bat`**. The dashboard opens at <http://localhost:3200>.
   <br><sub>If Windows says it protected your PC: **More info → Run anyway**.</sub>
7. **Connect Claude to it**, then fully quit and reopen the Claude app:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\jc.ps1 connect-claude
   ```

</details>

<details>
<summary><b>📨 Optional: let it submit forms for you</b></summary>

To have Job Copilot fill in and submit forms in a browser on your computer, install Playwright once:

```
python -m pip install --user playwright
python -m playwright install chromium
```

It uses your installed Chrome with its own Job Copilot profile. It never creates accounts, types passwords
or solves CAPTCHAs: when a form needs you, it opens it, filled in, for you to finish.

</details>

### Your first run

The dashboard's **Get started** page walks you through it:

1. 👤 Add **your name** and **where you can legally work**.
2. 📄 Upload your **master CV** (Word or PDF). Have more than one? Say which searches each one is for.
3. 🔎 Add **searches**: job titles, places, and on-site / hybrid / remote.
4. 💬 Fill in the **answer bank** (notice period, salary, visa…). Answer once, reused everywhere.
5. ▶️ Press **Run now**.

---

## 🗓️ Everyday use

1. Double-click **Start Job Copilot**, and press **Run now** if it's been a while.
2. Open **Review**: check the CV, cover letter and form answers. Edit anything, or leave **Notes to Claude** and **Re-tailor**.
3. Press **Approve and submit**.
4. Follow up from the **Tracker**: cards turn amber when a follow-up is due.
5. Double-click **Stop Job Copilot** when you're done.

> 💡 Want a particular company? Paste it into **Searches → Employer watchlist**.
> Found a job yourself? Press **Tailor this** on it.

## 💸 What it costs

**Claude** is included in your plan. **Apify** runs about $3–8 a month for twice-daily runs (the free credit covers light use).
**Firecrawl**'s free plan covers a few dozen career pages.

## 🔒 Privacy

- It runs on **your computer**, and the dashboard only accepts connections from it.
- Your CVs, answers and applications live in your own data folder and **never go into git**.
- What leaves your computer: search terms (to Apify and Firecrawl), postings and your CV text (to Claude, for
  scoring and tailoring), and each application (to the employer, when **you** submit it).

---

<details>
<summary><b>🧰 Commands, backups and updates</b></summary>

Run these in the `job-copilot` folder. On Windows, use `powershell -ExecutionPolicy Bypass -File .\jc.ps1 <command>`.

| Command | What it does |
|---|---|
| `./jc start` / `./jc stop` | Start or stop Job Copilot |
| `./jc update` | Update to the latest version |
| `./jc backup` | Back up everything (also in **Settings → Back up now**) |
| `./jc restore <file>` | Restore a backup, for example on a new computer |
| `./jc logs` | Show recent logs |
| `./jc` | List all commands |

**Moving to a new computer:** install there, copy your backup file across, and restore it.

</details>

<details>
<summary><b>🩺 Troubleshooting</b></summary>

| What you see | What to do |
|---|---|
| "Docker isn't installed" or "Docker didn't start" | Open Docker Desktop, wait until it's running, and try again. |
| The dashboard won't load | Double-click **Start Job Copilot** again, or check `./jc logs`. |
| *Run now needs the helper* | Start with the **Start** launcher or `./jc start`. On Windows, check Python is on PATH. |
| *Run now needs Claude Code* | Install Claude Code and sign in once. |
| A run stops early | Open **Settings → Runs** and read the run's log. Often a connector needs reconnecting. |
| Claude can't see Job Copilot | Run `./jc connect-claude`, then fully quit and reopen the Claude app. |
| "Port is already allocated" | Change `JC_PORT` or `RM_PORT` in `.env` and start again. |
| A master CV stays *Waiting for import* | It's imported on the next run. Press **Run now**. |

</details>

<details>
<summary><b>👩‍💻 For developers</b></summary>

```
job-copilot/
├── jc, jc.ps1            control script (setup, start, stop, backup, restore, update…)
├── docker-compose.yml    dashboard + Resume Matcher
├── RUN.md                the playbook Claude follows on every run
├── copilot/
│   ├── web.py            dashboard API (FastAPI)
│   ├── mcp_server.py     Claude's connector (MCP over stdio)
│   ├── db.py             SQLite schema and data folder layout
│   └── static/           the dashboard (plain HTML, CSS, JS)
├── helper/               runs on your computer: Run now, the schedule, form submission
└── tests/
```

The rules Claude follows are in [RUN.md](RUN.md): never invent facts, keep every master-CV bullet, and never
submit an application on its own. CVs are handled with [Resume Matcher](https://github.com/srbhr/Resume-Matcher).

</details>

<div align="center">
<br>
<b>Made for job seekers who'd rather spend their time on interviews than on forms.</b>
</div>
