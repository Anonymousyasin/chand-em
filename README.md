<div align="center">

# chand em

<sub>phone numbers in · accounts out</sub>

---

pulls fresh numbers from a Telegram OTP bot, mints the account over plain HTTP,
and writes one row per hit.

</div>

## install

one line, termux or linux:

```bash
curl -fsSL https://raw.githubusercontent.com/Anonymousyasin/chand-em/main/install.sh | bash
```

the installer clones to `~/.chand-em`, creates `config.json` from
`config.example.json` (and `chand_config.json` from `chand_config.example.json`),
builds `uid_scan` from `uid_scan.cpp` when g++ is present, and runs the telegram
login: the code goes to your phone, enter it at the prompt (or set `CHAND_CODE`).

if something is missing it prints the fix command (termux: `pkg install ...`).

## android apk

A standalone APK is built by GitHub Actions (`.github/workflows/android.yml`) with embedded Python, the GeckoView Firefox engine, `chand_numbers.py`, `chand_bypass.py`, the Vexnum feed and the accounts workbook viewer. No Termux or package installs are needed on the device.

- download the latest artifact from the workflow run, or a release APK from a `v*` tag
- grant **All files access** so files can be read and written under `/sdcard/AUTO_CREATE_CHAND`
- **Run** tab: pick a numbers file or point at a Vexnum folder containing `config.json` and the authorized Telegram session (default `/sdcard/AUTO_CREATE_CHAND/em`), then start; the live dashboard shows lanes, counts, latest account and log
- **Manual & 2FA** tab: create one account from a phone number, or generate a 6-digit code from a base32 secret
- **Records** tab: read `exports/accounts.xlsx`, view stats and check accounts (dead rows can be removed)

Outputs stay in `AUTO_CREATE_CHAND/exports/accounts.xlsx`. Builds are signed with the stable `chand numbers` release key supplied through the repository's `ANDROID_KEYSTORE_*` secrets.

## auto setup

`./setup.sh` in a checkout, or after a clone — config, `uid_scan` build and the
login, nothing else:

```bash
cd ~/.chand-em && bash setup.sh
```

## manual setup

1. clone and enter the project

   ```bash
   git clone https://github.com/Anonymousyasin/chand-em ~/.chand-em
   cd ~/.chand-em
   ```

2. install the runtime

   ```bash
   pkg install python git        # termux
   python3 -m pip install telethon
   ```

3. create your config

   ```bash
   cp config.example.json config.json
   ```

4. edit `config.json` with your telegram `api_id`, `api_hash` and `phone`

5. request the login code

   ```bash
   python3 login_step1.py
   ```

6. finish the login with the code telegram sends

   ```bash
   python3 login_step2.py 12345
   ```

7. start it

   ```bash
   python3 chand_em.py
   ```

## use

### chand_em.py — vexnum driver + signup menu

```text
1  auto run    acquire numbers and create accounts
2  test number acquire one number from the bot
3  records     view accounts.xlsx
4  settings
0  exit
```

flags:

```bash
python3 chand_em.py --run 5 --workers 4
python3 chand_em.py --acquire
python3 chand_em.py --run 5 --folder /sdcard/exports --password 'YourPass#1'
```

`--workers` is how many signups run at once. acquisition is one stream from the
bot; the signup side is what parallelises.

### chand_numbers.py — numbers tool

two modes: `1` auto number (vexnum bot feeder through `chand_em.EmSource`),
`2` numbers file (one number per line).

```bash
python3 chand_numbers.py                # interactive menu
python3 chand_numbers.py --file numbers.txt --run 5
```

### nameforge.py — identity forge

combinatorial first/last name identities, ~5.2B total.

```bash
python3 nameforge.py
```

### uid_scan — facebook uid scanner

`./uid_scan` (built from `uid_scan.cpp` when g++ was present) or `python3 uid_scan.py`.
menu: `1 scan`, `2 settings`, `3 view records`, `4 clean duplicates`, `0 exit`.
scan prompts a folder then a target live count; target mode walks until N new
accounts.

## what it writes

`accounts.xlsx` in the chosen folder, one row per account:

| column | source |
| --- | --- |
| `uid` | real, read from the `c_user` cookie facebook sets at creation |
| `pass` | your password, or a random one per account |
| `2fa key` | generated base32 secret |
| `cookie` | synthesized cookie header (datr, sb, c_user, xs, fr, wd) |

history goes to `number_runs.jsonl` next to the workbook.

## layout

```text
chand-em
├─ chand_em.py        menu, vexnum driver, signup loop
├─ chand_fast.py      http registration + xlsx writer
├─ chand_bypass.py    browser automation (chrome/firefox) for signup + otp
├─ chand_numbers.py   numbers tool: auto vexnum / numbers file
├─ nameforge.py       combinatorial identity forge
├─ uid_scan.cpp       uid scanner source (C++17)
├─ uid_scan.py        uid scanner (stdlib only)
├─ login_step1.py     request the telegram code
├─ login_step2.py     finish the login
├─ install.sh         one line setup
├─ setup.sh          auto setup: config, uid_scan build, login
├─ config.example.json  telegram login config template
└─ chand_config.example.json  browser tool config template
```

## config

| key | purpose |
| --- | --- |
| `api_id` / `api_hash` | telegram app credentials (`config.json`) |
| `phone` | telegram account number (`config.json`) |
| `session` | session file name (`config.json`) |
| `target_bot` | the OTP bot to drive (`config.json`) |
| `start_command` | command that opens its menu (`config.json`) |
| `mail` | otp service: mailtm / imap / manual (`chand_config.json`) |
| `engine` | browser: auto / chrome / firefox (`chand_config.json`) |

`config.json`, `chand_config.json`, `auth_state.json` and the session files stay
local and are git-ignored.
