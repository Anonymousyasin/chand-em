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

then fill in `~/.chand-em/config.json` and run `python3 chand_em.py` from `~/.chand-em`.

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

menu:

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
├─ login_step1.py     request the telegram code
├─ login_step2.py     finish the login
├─ install.sh         one line setup
└─ config.example.json
```

## config

| key | purpose |
| --- | --- |
| `api_id` / `api_hash` | telegram app credentials |
| `phone` | telegram account number |
| `session` | session file name |
| `target_bot` | the OTP bot to drive |
| `start_command` | command that opens its menu |

`config.json` and the session files stay local and are git-ignored.
