# 📚 WordList Week Pack

Turn one spelling list into six printable worksheets for Years 1–8. Choose a theme or paste your own words, then preview the pack and print or save it as a PDF.

**Live demo:** [wordlist.9l.nz](https://wordlist.9l.nz)

![WordList Week Pack screenshot](docs/screenshot-home.png)

```text
Year + theme + count --> Python server --> Codex CLI (Muse)
                                                |
                                           AI words
                                                |
Browser word banks (if AI is unavailable) ------+
                                                v
Type or paste words ------------------> Editable list
                                                |
                                                v
                                        Six-page pack
```

| Feature | What you get |
| --- | --- |
| ✨ AI word lists | NZ spelling, four year bands, six themes and 8, 12 or 16 words |
| ✏️ Practice | Word search, scramble, missing letters, tracing, flashcards and a spelling test |
| 🖨️ Printing | A4 or Letter, three difficulty levels and an optional answer key |
| 🏡 Offline use | Built-in word banks and manual lists work in the browser |

## Run locally

From the project directory with Python 3.9 or newer, run

```sh
python3 server.py
```

Open [127.0.0.1:18891](http://127.0.0.1:18891/). Set `PORT` to change the port. The server uses only the Python standard library.

AI generation uses the Codex CLI through a Muse subscription. Make sure `codex` is on the server user's `PATH` and signed in. If AI is unavailable, the browser selects words from the matching built-in bank. Typed and pasted lists stay in the browser.

## Deploy with systemd

```sh
sudo install -d /opt/wordlist-week-pack
sudo install -m 644 index.html server.py /opt/wordlist-week-pack/
sudo install -m 644 wordlist-week-pack.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now wordlist-week-pack
curl http://127.0.0.1:18891/api/health
```

The supplied unit runs as root. Keep its files root-owned and configure Codex for that account. For public access, use a reverse proxy with HTTPS, a response timeout above 90 seconds and an `X-Forwarded-For` header overwritten with the client IP.

`POST /api/words` accepts JSON such as `{"level":"Year 3-4","theme":"Animals","count":12}` and returns a `words` array. Requests are limited to 20 per IP per hour. The server runs up to four Codex jobs at once and caches up to 1,024 lists in memory for six hours. Append `?fresh` to request a new list.

[MIT License](LICENSE) © 2026 Ethan Huang
