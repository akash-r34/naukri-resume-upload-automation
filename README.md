# Naukri.com Daily Resume Upload Automation

A Python script that, once per day, creates a freshly dated copy of your resume,
logs into your Naukri.com profile, and re-uploads it — replacing the old one.
Re-uploading keeps your profile "recently updated" so it ranks higher in recruiter
searches. Runs unattended via Windows Task Scheduler (or cron).

- **Browser automation:** Playwright (bundles its own Chromium — no driver headaches)
- **Credentials:** stored in a separate `config.ini`, never in the code
- **Alerts:** rotating log file + email notification on failure

---

## 1. Requirements

- Windows 10/11 (also works on macOS/Linux)
- Python 3.9 or newer — <https://www.python.org/downloads/>
  - On the installer, tick **"Add Python to PATH"**.

---

## 2. Installation

Open **Command Prompt** (or PowerShell) in this project folder and run:

```bat
pip install -r requirements.txt
playwright install chromium
```

`playwright install chromium` downloads the browser Playwright uses. Run it once.

---

## 3. Configuration

1. Copy the template to a real config file:

   ```bat
   copy config.example.ini config.ini
   ```

   (macOS/Linux: `cp config.example.ini config.ini`)

2. Open `config.ini` and fill in:
   - **[credentials]** — your Naukri email/phone and password.
   - **[profile]** — your `name` and target `position`. These build the file name
     `Name_Position_DDMMYYYY.pdf` (spaces become underscores).
   - **[files]** — `master_resume` = full path to your original resume (never modified);
     `output_dir` = folder where dated copies are saved.
   - **[settings]** — `headless = true` for the scheduled job, `false` to watch it while testing.
   - **[email]** — set `enabled = false` to skip emails, or fill in SMTP details for alerts.

> **`config.ini` holds your password — keep it private. It is already git-ignored.**

### Gmail alerts (App Password)

Gmail blocks your normal password over SMTP. To enable email alerts:

1. Turn on **2-Step Verification**: <https://myaccount.google.com/security>
2. Create an **App Password**: <https://myaccount.google.com/apppasswords>
3. Paste the 16-character value into `smtp_pass` in `config.ini`.

Other providers: just set `smtp_host` / `smtp_port` accordingly (Outlook: `smtp.office365.com`, port `587`).

---

## 4. First live test (walkthrough)

The script uses a **saved browser session**: you log in once interactively (clearing
any OTP/CAPTCHA), and after that the headless daily runs reuse that session.

**Step 1 — first run, visible, to establish the session**

1. In `config.ini`, set `headless = false`.
2. Run:

   ```bat
   python naukri_upload.py
   ```

3. A Chromium window opens and the script fills your email/password.
4. **If Naukri shows an OTP or CAPTCHA, complete it in that window** — the script
   waits up to 3 minutes for you to finish.
5. It then opens your profile and uploads the resume. Watch the terminal / 
   `logs/naukri_upload.log` for `Resume uploaded successfully`.
6. Confirm in Naukri ▸ **View profile** ▸ **Resume** that the new dated filename appears.

> The session is now saved in the `.browser_profile` folder (git-ignored).

**Step 2 — confirm headless reuse works**

1. Set `headless = true` in `config.ini`.
2. Run `python naukri_upload.py` again.
3. The log should say `Existing session is valid; skipping login.` followed by a
   successful upload — **no browser window, no OTP**. This is what the scheduler runs.

**Step 3 — test the failure alert (optional)**

Temporarily put a wrong password in `config.ini` **and delete the `.browser_profile`
folder** (so it's forced to log in), run the script, and confirm you receive the
"FAILED" email and the log records the error. Restore the correct password and
re-do Step 1 afterward.

### If you ever get a login-failure email later

Naukri may eventually expire the session or demand a fresh OTP. When that happens:
delete the `.browser_profile` folder, set `headless = false`, and repeat Step 1 to
re-establish the session.

### What to send me if a selector breaks

If login or upload fails with a selector/timeout error, run with `headless = false`,
reproduce it, and send me: (a) the error line from `logs/naukri_upload.log`, and
(b) right-click the failing field → **Inspect** → copy its `id`/`class`. I'll update
the selector constants accordingly.

---

## 5. Schedule it to run daily (Windows Task Scheduler)

### Option A — one command (run Command Prompt **as Administrator**)

Adjust the paths to your machine, then run on one line:

```bat
schtasks /Create /SC DAILY /TN "Naukri Resume Upload" /ST 09:00 /TR "\"C:\Path\to\python.exe\" \"C:\Path\to\Naukri Resume upload automation\naukri_upload.py\""
```

- Find your Python path with: `where python`
- `/ST 09:00` = run daily at 9:00 AM (24-hour clock). Change as you like.

### Option B — GUI

1. Press **Win**, type **Task Scheduler**, open it.
2. **Create Task…** (not "Basic Task").
3. **General** tab: name it `Naukri Resume Upload`; select **Run whether user is logged on or not**.
4. **Triggers** tab → **New…** → **Daily**, set your time → **OK**.
5. **Actions** tab → **New…**:
   - **Program/script:** full path to `python.exe`
   - **Add arguments:** `"naukri_upload.py"`
   - **Start in:** the full path to this project folder (no quotes) — this matters so
     `config.ini` and `logs/` are found.
6. **OK**, enter your Windows password if prompted.
7. Right-click the task → **Run** to test it now, then check `logs/naukri_upload.log`.

> Tip: use a virtual environment's `python.exe` if you created one, e.g.
> `C:\Path\to\project\.venv\Scripts\python.exe`.

### Cron (macOS / Linux — optional)

```cron
0 9 * * * cd "/full/path/to/Naukri Resume upload automation" && /usr/bin/python3 naukri_upload.py >> logs/cron.log 2>&1
```

Edit with `crontab -e`. The `0 9 * * *` means 9:00 AM daily.

---

## 6. If the selectors break

Naukri occasionally changes its HTML, which can break login or upload. The selectors
live as named constants near the top of `naukri_upload.py`:

```python
SEL_USERNAME       = "#usernameField"
SEL_PASSWORD       = "#passwordField"
SEL_LOGIN_SUBMIT   = "button[type='submit']"
SEL_RESUME_INPUT   = "#attachCV"
```

To fix: open the relevant Naukri page in Chrome, right-click the field/button →
**Inspect**, find its `id`/class, and update the matching constant. Set
`headless = false` while debugging so you can see what the script sees.

---

## Files in this project

| File | Purpose |
|------|---------|
| `naukri_upload.py` | The automation script |
| `config.example.ini` | Template — copy to `config.ini` and fill in |
| `config.ini` | Your real credentials (git-ignored, you create it) |
| `requirements.txt` | Python dependency (Playwright) |
| `logs/naukri_upload.log` | Rotating run log (auto-created) |
| `.gitignore` | Keeps secrets, logs, and generated files out of git |

---

## Notes & disclaimer

- Automating logins may be against Naukri's Terms of Service; use at your own discretion.
- The script never modifies your master resume — it only makes dated copies.
- If you change your Naukri password, update `config.ini`.
