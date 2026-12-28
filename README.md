<p align="center"><img src="https://raw.githubusercontent.com/aynmen/osintpeek/main/assets/logo.png" width="220" alt="OsintPeek logo: a man with a magnifying glass among many numbers"></p>

<h1 align="center">OsintPeek</h1>

OsintPeek is a free OSINT (open-source intelligence) tool for Linux and Windows. You enter a username, a full name, an e-mail address, a telephone number or a domain, and it collects what is publicly visible about it: accounts on up to about 36,700 sites, how those accounts are connected, and the subdomains of a domain. You can use it in its own window or on the command line. It needs no account and no API key, and its interface speaks eleven languages.

<p align="center"><img src="https://raw.githubusercontent.com/aynmen/osintpeek/main/assets/screenshot.png" width="720" alt="The start page of OsintPeek: one search box, and buttons for the kind of input"></p>

> [!WARNING]
> **The Windows version is not signed.** Windows SmartScreen or an antivirus program may warn about `osintpeek-setup.exe`, or even call it malicious. Expect this: a signature costs money, and this project has none. The file contains no malware, and its source code is in this repository. Download it only from the [release page](https://github.com/aynmen/osintpeek/releases/latest) and compare it with `SHA256SUMS` there. If the checksum differs, do not run it.

## What is new in 0.22.0

**Full search**
- About 5,700 sites that the program did not understand now give a clear answer, among them forums that answer in about 30 languages.
- 439 sites are asked at their new address, and about 400 GitLab sites now say whether an account exists.
- The search covers about 27,100 sites (full) or 36,700 (widest). The widest search, added in 0.21.0, brings about 9,600 small servers and wikis on top of the full one.

**False and useless answers**
- About 1,800 sites that are dead, or that give every name the same answer, were removed. So the total is lower than the 38,500 of 0.21.0, although more of the sites give a usable answer.
- A profile that Facebook hides is no longer reported as "not found".
- Sites that answer "HTTP 400" for a missing name, such as Wattpad, are read correctly.

**Quick search**
- In a test with one real account for each of 850 sites, 697 were found without a browser. Before the repairs it was 658 of 861.
- MyAnimeList, Vimeo, Strava, Unsplash, SlideShare, ThemeForest and others work again.
- Instagram and Snapchat are listed in every search as *review*, with a note to open the link, refresh the page and check. Such an entry does not mean that the account exists.

**Known limits:** Snapchat refused every request from the program when this version was made, and about 130 sites of the quick search did not answer in the test, mostly because they ask for a human check.

## What it does

| | |
|---|---|
| **Username search** | Checks one name or a whole list. Every hit is compared with the site's answer for a made-up name, which removes most false results |
| **Account numbers** | Finds the account behind a Steam ID or the number of a VK, GitHub, ORCID or other account, and the username that belongs to it |
| **Tor and I2P** | Also asks `.onion` and `.i2p` sites if you run Tor or I2P |
| **Name search** | Asks sites that allow a search by full name, and tries usernames made from it, also from Arabic names |
| **Connections** | Reads public profiles, follows the links that their owners placed there, and groups accounts that probably have the same owner, with the evidence for it |
| **Domains** | Collects subdomains from public records, with DNS, registration and hosting data. Contacts the hosts only if you ask for it |
| **E-mail** | Looks for the whole address in 88 public sources and lists the names, accounts and pages that show exactly this address |
| **Recent posts** | Shows the latest public posts of confirmed accounts on Bluesky, Mastodon, Hacker News, DEV, Medium, Lemmy and Telegram channels |
| **Picture search** | In the graphical interface: finds other pages that show a copy of the same picture as a confirmed account, for one picture or for all of them |
| **Companies** | In a search by full name: posts in companies from LittleSis and the official French register |
| **Data leaks** | Lists the known leaks of a domain, and tells you which known leaks contain your own address, without an API key and without showing passwords |
| **Telephone** | Reads the country, type and first carrier of a number offline |
| **Map** | Shows the places that profiles state, with the accounts, their pictures and a short bio in a circle around each place |
| **Watching** | Repeats a search and reports what changed |
| **Evidence** | Saves pages and screenshots with SHA-256 checksums, so later changes can be noticed |
| **Presentation** | Account cards, a graph, a map and a timeline; reports in HTML, JSON, CSV, Excel, PDF and more |

It uses public pages only. It does not log in, solve CAPTCHAs by itself, or test whether an address is registered somewhere.

- [Install](#install): [Windows](#windows), [Linux](#linux), [with pip](#with-pip), [from source](#from-source), [container](#container)
- [Quick start](#quick-start) · [Graphical interface](#graphical-interface) · [Command line](#command-line)
- [Linux and Windows compared](#linux-and-windows-compared)
- [Output for other programs](#output-for-other-programs): JSON, CSV, exit codes
- [When something does not work](#when-something-does-not-work)
- [How results are judged](#how-results-are-judged) · [Privacy](#privacy) · [Responsible use](#responsible-use)

## Install

Download the file for your system from the [latest release](https://github.com/aynmen/osintpeek/releases/latest). `SHA256SUMS` there lets you check it.

### Windows

Run `osintpeek-setup.exe` and follow the steps. It needs 64-bit Windows 10 (version 1809 or newer) or Windows 11, and about 1 GB of space.

- Everything is inside the file: Python, the program window, and a browser for blocked sites. The installer downloads nothing, and it needs no administrator because it installs for your account only.
- **Warning from Windows:** the file is not signed, so SmartScreen may say that the publisher is unknown. Choose *More info*, then *Run anyway*. To check the file first, run `Get-FileHash osintpeek-setup.exe` in PowerShell and compare the result with `SHA256SUMS`.
- **Update:** run the newer file. Your searches and settings stay.
- **Remove:** in the Windows settings under *Installed apps*, or in the program under *Settings*, *Program*.
- **Command line:** `%LOCALAPPDATA%\Programs\OsintPeek\bin\osintpeek.cmd`

### Linux

| Your distribution | File | What to do |
|---|---|---|
| Ubuntu, Mint, Pop!_OS, Debian, Kali | `osintpeek.deb` | Double-click, then *Install* |
| Fedora, RHEL, Rocky, AlmaLinux, openSUSE | `osintpeek.rpm` | Double-click, then *Install* |
| Arch, Manjaro, CachyOS, and wherever the others do not open | `osintpeek-linux.tar.gz` | Unpack it, then double-click `osintpeek-installer` |
| Any, in a terminal | `osintpeek-linux.run` | `sh osintpeek-linux.run`, without `sudo` |

Then open OsintPeek from the applications menu. The first start downloads the window library, a browser for blocked sites and the full site list. It needs the internet and about 2.5 GB of space. Your system asks for the password itself; OsintPeek never sees it.

```bash
sh osintpeek-linux.run --uninstall     # removes the program; your searches stay
sh osintpeek-linux.run --no-system     # without administrator rights
sh osintpeek-linux.run --no-browser    # without the browser for blocked sites
```

Not supported: NixOS, and releases that are no longer maintained, such as Debian 11. On Alpine there is no browser for blocked sites. On aarch64 the window needs glibc 2.39; elsewhere the interface opens in the web browser. If the installation fails, the details are in `~/.cache/osintpeek-install.log`.

### With pip

Needs Python 3.10 or newer, on either system. [pipx](https://pipx.pypa.io) keeps it apart from other programs:

```bash
pipx install "osintpeek[app,photos,browser]"        # or: pip install, inside a virtual environment
osintpeek setup browser                             # the browser for blocked sites
osintpeek ui
```

`pip install osintpeek` alone gives you the command line; `osintpeek ui` then opens in your web browser.

### From source

Needs Python 3.10 or newer, on either system.

```bash
git clone https://github.com/aynmen/osintpeek.git && cd osintpeek
# Linux
python3 -m venv .venv && source .venv/bin/activate
pip install -c osintpeek/data/constraints.txt -e ".[app,photos,browser]"
playwright install --only-shell chromium
```

```powershell
# Windows (PowerShell), in the downloaded folder
py -m venv .venv; .venv\Scripts\Activate.ps1
pip install -c osintpeek/data/constraints.txt -e ".[app,photos,browser]"
playwright install --only-shell chromium
```

The parts in brackets are optional: `app` is the window, `photos` compares profile pictures, and `browser` rechecks blocked sites. `constraints.txt` holds the library versions that this release was tested with.

To build the installers, on Linux: `python packaging/build_installer.py` and `python packaging/build_windows.py`. They are written to `dist/`.

### Container

```bash
podman build -t osintpeek .
mkdir -p results
podman run --rm -it --userns=keep-id -e HOME=/tmp -v "$PWD/results:/home/app/results" osintpeek search alice
# Docker: use --user "$(id -u):$(id -g)" instead of --userns=keep-id
```

The graphical interface does not work inside a container.

### Coming from usertrace

OsintPeek was called usertrace until version 0.15. The new installers replace it and keep using your existing searches, settings and site lists where they are. The command `usertrace`, `python -m usertrace` and `usertrace.api` still work. If you installed it with pip, run `pip uninstall usertrace` first.

## Quick start

```bash
osintpeek ui                       # the graphical interface
osintpeek doctor                   # checks that everything works on this computer
osintpeek sites update             # adds thousands of sites to the built-in 80
osintpeek search alice             # searches; asks before it saves anything
```

On Windows, the interface is in the Start menu. In a terminal, replace `osintpeek` with the full path, or set a short name first:

```powershell
Set-Alias osintpeek "$env:LOCALAPPDATA\Programs\OsintPeek\bin\osintpeek.cmd"
osintpeek search alice
```

The long lists come from [WhatsMyName](https://github.com/WebBreacher/WhatsMyName) (CC BY-SA 4.0), [Sherlock](https://github.com/sherlock-project/sherlock) and [Maigret](https://github.com/soxoj/maigret) (both MIT).

## Graphical interface

```bash
osintpeek ui                       # opens in its own window
osintpeek ui --browser             # uses the web browser instead
osintpeek ui --install-shortcut    # adds it to the applications menu (Linux)
```

- **Start page:** one box for a username, name, e-mail address, telephone number or domain. The kind is recognised as you type.
- **Results:** a card per account with its picture and main facts, plus a summary, a graph, a map and a table. Results appear while the search runs.
- **Graph:** right-click an element to search further from it. You can add notes, flags and links, undo, find the path between two elements, and save the graph as a picture, GraphML, CSV or a file to open later.
- **Map:** click a place to see its accounts around it; point at one to enlarge its name, picture and bio. The map is built in, and no map service is asked. It shows what people wrote, not where they are.
- **Leaks:** *My address in leaks* asks XposedOrNot and LeakCheck, which receive the address. With your own Have I Been Pwned key, only that service is asked.
- **Pictures** stay in memory until you press *Download*.
- **Picture search:** on the page *Profile pictures*, click a picture of a confirmed account and press *Search for this picture*. *Search for these pictures* at the end of the page searches for the pictures of all confirmed accounts, and for up to six pictures from the latest public posts of each account on Instagram, TikTok, Telegram channels, Bluesky, Mastodon, Flickr and DeviantArt. The pictures are sent to Yandex, and only when you press one of these buttons. Every hit is compared with the original on your computer, so that only copies of the same picture are listed: resized, compressed again or cut to a square. If such a page is an account, one click searches for its username. It needs the browser part. Plain pictures, most default pictures and the heads of Minecraft figures are left out. **A copy does not prove that it is the same person**, because anybody can reuse a picture.
- **Saving:** results are temporary until you press *Save*. The program asks before it closes with unsaved results. Only watches are always saved, because they compare with earlier rounds.
- **Languages:** English, Arabic, Spanish, French, German, Portuguese, Russian, Simplified Chinese, Traditional Chinese, Japanese and Korean. Choose one at the top of the window. The interface starts in English and remembers your choice. The translations were made by an AI model; corrections in `osintpeek/locale/` are welcome.
- **Colours** follow the light or dark theme of your device, and change with it at once. The moon button keeps them light or dark if you prefer.

The interface runs on your computer only and refuses requests from any page but its own.

## Command line

### Searching

```bash
osintpeek                                           # asks for a username or a name
osintpeek search alice bob -f names.txt             # several, plus a text file
cat names.txt | osintpeek search -f -               # from standard input
osintpeek search --name "Jane Doe"                  # by name, and by usernames made from it
osintpeek search --name "Jane Doe" --name-only      # only accounts that display this name

osintpeek search alice --depth quick                # well-known sites (about 850)
osintpeek search alice --depth full                 # every small forum too (about 26,000)
osintpeek search alice --depth widest               # also the smallest servers and wikis (about 36,700, slow)
osintpeek search john_doe --variants                # also john.doe, john-doe, johndoe
osintpeek search john_doe --smart --year 1990       # also digits, years, other spellings, Arabic and Latin script
osintpeek search 'john{?}doe'                       # john_doe, john-doe, john.doe
osintpeek search jane doe --permute                 # combinations: janedoe, doe_jane, ...
osintpeek search alice --deep                       # follow usernames linked from two or more profiles
osintpeek search jane@example.com --chain 2         # from an address to accounts, and on from there

osintpeek search alice --only GitHub,Reddit         # choose sites
osintpeek search alice --exclude TikTok --category coding,social
osintpeek search alice --country 'fr,de'            # '!ru' leaves a country out
osintpeek search alice --strict                     # only confirmed results
osintpeek search alice --keywords python,berlin     # mark profiles that contain these words
osintpeek search alice --compare-photos             # link accounts with the same picture
osintpeek search alice --archive                    # when the profiles were first archived
osintpeek search alice --browser                    # recheck blocked sites with Chromium
osintpeek search alice --by-hand                    # shows you the pages that ask for a check
osintpeek search alice --screenshots --open         # pictures of the confirmed pages; open them too

osintpeek search --id-type steam 76561197960287930  # by account number; also STEAM_0:0:11101
osintpeek search --id-type github 583231            # leads to the username as well
osintpeek search alice --tor --i2p                  # .onion and .i2p sites too

osintpeek search alice --proxy socks5://127.0.0.1:9050
osintpeek search alice --proxy-file proxies.txt     # one per line; rotated
osintpeek search alice -c 20 --rate 1 --retries 4   # gentler
osintpeek search --name "Jane Doe" --dry-run        # show the plan only
```

`--name` asks 23 public sources that allow a search by name. Facebook, LinkedIn, Instagram and X require a login for that, so OsintPeek gives you ready links instead.

A name is always searched as a whole, in any script. It is searched in the language in which you write it and is not translated; `--smart` adds other spellings, other scripts and usernames made from the name. An account must show the first **and** the last part together; with three or four parts it may leave out a middle name, but not show another one. Accounts under usernames guessed from the name count only if their page shows the name. An e-mail address is searched as a whole as well, never by the part before the @: `osintpeek email ADDRESS --owner` asks 88 public sources, among them 65 forums, and lists the names, accounts and pages that show exactly this address. Google and similar engines refuse automatic searches, so they are not among them.

**Account numbers** stay the same when somebody changes the username. The kinds are `steam`, `vk`, `ok`, `github`, `stackoverflow`, `osu`, `deezer`, `bilibili`, `blogger`, `yelp`, `yandex` and `orcid`. A hit is compared with a number that nobody has, because a made-up one could belong to somebody.

**Tor and I2P** have to run on your computer already; OsintPeek finds the Tor service, the Tor Browser and the I2P router at their usual ports, and `--tor-proxy` and `--i2p-proxy` take another address. Only `.onion` and `.i2p` sites go that way. All others still see your own address, unless you also use `--proxy`. The names of hidden sites are never sent to the ordinary DNS. Few such sites have public profiles: four are built in, and `sites update` adds the ones that Maigret knows.

**Instagram, Snapchat, Threads, Facebook, Patreon, Bandcamp and about 80 others** often show their pages only to a browser, so OsintPeek opens them in Chromium by itself, for the first five usernames of a search. It needs the browser part and no login. Longer lists need `--browser`.

**No answer is not "no account".** Instagram and Snapchat are listed in every search as *review*, whatever the program saw, with a note to open the link, refresh the page and check. Below the results, the closed list *Open these by hand* lists the well-known sites that refused, or that say the same of a restricted profile and of a name that nobody has, as Facebook does. Open such a link in your own browser and press *The account exists* or *There is no account*: the answer goes into the results and the reports, and a later recheck keeps it. Sites that turn away a request that looks like a browser are asked once more under the plain name of the library that sends it (`python-httpx`).

**Blocked sites:** `--browser` loads all of them again with Chromium. With `--by-hand`, a window shows you up to 15 well-known sites that still ask for a check. You complete it, and the search reads the page behind it. Nothing is solved automatically, and the window keeps no cookies. Some sites refuse this window too.

### Saving, continuing and watching

Nothing is saved without your consent. `--save` saves to `results/<time>`, `-o DIR` to a folder of your choice, and `--no-save` never asks.

```bash
osintpeek search alice -o results/alice --format all
osintpeek search --resume results/alice             # continue; blocked sites wait for their retry time
osintpeek search --resume results/alice --recheck   # look again and show what changed
osintpeek search alice --watch 24 -o results/alice  # the same every 24 hours
osintpeek diff results/old results/new              # compare two saved scans
osintpeek export results/alice -o shared --redact   # a copy without personal details or raw data
osintpeek purge --older-than 30                     # delete old results; asks first
```

| Format | Files |
|---|---|
| Default: `json`, `csv`, `html`, `graph` | `report.json`, `report.csv`, `report.html`, `graph.json`, `graph.dot` |
| `xlsx`, `md`, `txt`, `ndjson` | Excel, Markdown, a list of links, one JSON object per line |
| `neo4j`, `graphml` | Neo4j; Gephi, yEd and Cytoscape |
| `pdf` | For printing; needs the optional browser |

### Domains

```bash
osintpeek domain example.com                        # from public records only
osintpeek domain example.com --username alice --people results/alice
osintpeek domain example.com --watch 24 -o results/example
osintpeek domain example.com --probe --scope app.example.com --screenshots
```

Names come from crt.sh, Cert Spotter, Wayback Machine, HackerTarget, Anubis, RapidDNS, Subdomain Center, urlscan.io and THC. OsintPeek adds DNS records, registration data and the hosting network, and warns when mail could be forged in the domain's name.

`--probe` contacts the hosts with ordinary read-only requests. Use it only where you have permission. OsintPeek does not guess names or paths, and a `potential_takeover` hint is a reason to check a record, not proof.

### Other lookups

```bash
osintpeek profile https://github.com/octocat        # read one page
osintpeek email jane@example.com --owner            # what its owner publishes under it
osintpeek phone +966501234567                       # country, type, first carrier; offline
osintpeek links "Jane Doe"                          # ready web searches
osintpeek links "Jane Doe" --city Oslo --filetype pdf   # with the search templates
osintpeek links "Jane Doe" --template '"{target}" site:{domain}' --domain example.com
osintpeek document report.pdf                       # author, software, dates
osintpeek places results/alice                      # places that the profiles state
osintpeek evidence results/alice                    # pages, pictures and checksums; --check verifies them
osintpeek summary results/alice --model qwen3:8b    # by an AI model on this computer
osintpeek breach me@example.com --mine              # known data leaks; HIBP_API_KEY is optional
osintpeek mcp --config                              # let AI programs use OsintPeek (read-only)
```

### Sites and sources

```bash
osintpeek sites list
osintpeek sites check --prune                       # stop using rules that no longer work
osintpeek sites explain GitHub --username octocat   # why does this site answer like that?
osintpeek sites validate my-sites.yaml              # find mistakes in a site file
osintpeek sources --disable npm,RDAP                # stop asking some outside sources
osintpeek lang de                                   # language of the terminal; --lang en for one run
```

To add sites, pass a file with `--sites`, or put it into the folder `sites.d` of the data folder:

```yaml
sites:
  - name: Example
    url: https://example.com/{username}
    probe_url: https://example.com/api/users/{username}  # optional, requested instead of url
    category: social
    username_regex: "[a-z0-9_]{3,20}"
    present_text: ['"username":']       # any of these proves the account exists
    absent_text: ["User not found"]     # any of these proves it does not
    absent_status: [404]
    known: [alice]                      # a real account, for `sites check`
```

Other keys: `tier` (1 to 3), `absent_body`, `block_text`, `present_status`, `method`, `body`, `headers`, `strip_chars`, `follow_redirects`, `requires_browser`, `nsfw`, `disabled`, and for account numbers `id_type`, `unused` and `leads_to`.

### From Python

```python
from osintpeek.api import search   # asearch() for asyncio programs

for account in search(["octocat"], only=["GitHub", "GitLab"]):
    print(account.site, account.score, account.url)
```

## Linux and Windows compared

Both versions are built from the same code. Options, filters, JSON, CSV and exit codes are identical. These differences are intended:

| | Linux | Windows |
|---|---|---|
| Installer | Downloads what is missing; uses the Python of the system if it is recent enough | Brings everything along, downloads nothing |
| Program | `~/.local/share/osintpeek-app` | `%LOCALAPPDATA%\Programs\OsintPeek` |
| Searches | `~/osintpeek/results` | `%USERPROFILE%\osintpeek\results` |
| Settings | `~/.config/osintpeek` | `%APPDATA%\osintpeek` |
| Site lists | `~/.local/share/osintpeek/sites.d` | `%LOCALAPPDATA%\osintpeek\sites.d` |
| Menu entry | `osintpeek ui --install-shortcut`, or the installer | The installer |
| Saved files | Readable by your account only (mode 0600) | Protected by the permissions of your user folder |

In a terminal, results are saved to `results` in the current folder.

## Output for other programs

**Exit codes**

| Code | Meaning |
|---|---|
| 0 | Finished. Finding no account is also a success |
| 1 | It ran, but something failed: a site list could not be downloaded, a page could not be read, a check was negative |
| 2 | Nothing was done: wrong options or input, a missing or damaged file, or no permission to write |
| 130 | Stopped with Ctrl+C. Results so far are kept if the search was being saved |

Results go to standard output and errors to standard error.

**report.json** is UTF-8 with `\n` line ends. Field names and codes are always English.

```json
{"schema": 1,
 "meta": {"tool": "osintpeek 0.22.0", "usernames": ["alice"], "complete": true, "...": "..."},
 "results": [{"username": "alice", "site": "GitHub", "url": "https://github.com/alice",
              "status": "found", "category": "coding", "confidence": "confirmed", "score": 95,
              "http_status": 200, "reasons": ["control_absent"], "metadata": {}, "name_match": null,
              "via_browser": false, "facts": {}, "links": [], "derived": false, "picture_hash": "",
              "keywords": [], "found_via": ""}]}
```

A domain scan has `subdomains` instead of `results`. `schema` grows when a field disappears or changes its meaning; new fields can appear at any time.

**report.csv** is UTF-8 with commas and `\r\n` line ends (RFC 4180). Its columns are `username, site, category, status, confidence, score, url, http_status, derived_query, name_match, title, name, description, avatar, facts, links, found_via, keywords, reasons`. A cell that a spreadsheet would run as a formula starts with an apostrophe.

Network failures have the same code in `reasons` on both systems: `timeout`, `no_such_host`, `dns_failed`, `connection_refused`, `connection_failed`, `connection_lost`, `bad_certificate`, `tls_failed`, `proxy_failed`, `all_proxies_failing`, `too_many_redirects`, `bad_address` and `bad_answer`.

`osintpeek doctor --json` prints `{"tool", "ok", "checks": [{"name", "status", "detail", "solution"}]}`, where `status` is `ok`, `warning` or `error`.

## When something does not work

```bash
osintpeek doctor                                    # or --doctor; --offline skips the connection
osintpeek search alice --log-file scan.log          # every request, retry and cause, with times
osintpeek search alice --debug                      # the same in the terminal
```

`doctor` checks Python, the libraries, the folders, the site lists, the connection, the window and the browser, and says what to do about each problem. Logs contain no proxy passwords, and e-mail addresses and telephone numbers are removed.

| Problem | What helps |
|---|---|
| Many sites are `blocked` | Wait, use fewer requests (`-c 20 --rate 1`), or try `--browser`, `--by-hand` or a proxy |
| "is open in another program" (Windows) | Close the report in Excel, then run the command again |
| An account exists but is `not_found` | The site has changed: `osintpeek sites update`, then `osintpeek sites explain SITE` |
| The window does not open | `osintpeek ui --check`; the interface also works with `--browser` |

## How results are judged

| Result | Meaning |
|---|---|
| `confirmed` | 70 points or more: the page names the user, and the site rejects made-up names, twice |
| `probable` | 45 to 69: likely, with less evidence |
| `review` | Below 45: weak or contradictory evidence |
| `needs_browser`, `blocked` | The site did not answer the question. **This does not mean that the account is missing** |
| `not_found`, `invalid` | The site has no such user, or does not allow such a name |
| `error` | A network failure, or the site gives the same answer for every name |

For each hit OsintPeek asks the same site for a random name of the same kind, and does it again with another one. If both names get the same page, the hit is dropped. Parked domains, empty pages, bare login forms and "not found" pages are taken out of the unconfirmed results too; the interface lists them under "Filtered out as noise". `--no-control` turns this off. The column `reasons` lists the evidence.

Accounts are then grouped by owner, with points for each kind of evidence: links in both directions (75), the same published e-mail address (60), a link in one direction, the same website or the same picture (45), the same full name or a similar bio (25), the same username or place (10), and the same language (5). A total of 70 is `confirmed`, 45 `likely` and 35 `review`. These are estimates, not probabilities.

Known limits: OsintPeek does not solve CAPTCHAs by itself, imitate a browser's TLS fingerprint or disguise itself; with `--by-hand` you complete the checks. Chromium and that window cannot use SOCKS5 proxies with a password. It does not read `robots.txt`, because it asks for single public pages and does not crawl; leave out sites that forbid automatic requests with `--exclude`.

## Privacy

- Usernames are sent to the sites that are checked, names and e-mail addresses to the public sources that are searched, and domains to the public records. The leak check sends your own address to the services named above. The picture search sends pictures of confirmed accounts to Yandex, and only after you press its button. Nothing else leaves your computer.
- `export --redact` removes e-mail addresses, telephone numbers, places, work details, identifiers and pictures. It keeps usernames, display names and links, so the copy is **not anonymous**.
- Share an export, not the folder of a scan: `scan.db` holds the raw data. Saved files are not encrypted.
- OsintPeek does not guess e-mail addresses, does not test whether an address or number is registered somewhere, and does not recognise faces. Pictures and addresses are not collected from platforms for children.

## Project structure

| Part | Files in `osintpeek/` |
|---|---|
| Command line | `cli.py` (start), `cli_parser.py` (options), `common.py` (terminal), `cli_*.py` (commands), `doctor.py` |
| Search | `variations.py`, `noise.py`, `pivots.py`, `dorks.py`, `scan.py`, `engine.py` (requests at once), `verifier.py` (judgement), `extract.py`, `links.py`, `identity.py`, `chain.py`, `people.py`, `photos.py`, `pictures.py`, `picture_search.py` |
| Domains | `domain_scan.py`, `domains.py`, `providers.py`, `fingerprint.py` |
| Network and files | `net.py`, `browser.py`, `by_hand.py`, `hand_window.py`, `files.py`, `store.py` |
| Sites | `sites.py`, `importers.py`, `diagnose.py`, `data/` (the list for `--depth widest` is made by `packaging/collect_sites.py`) |
| Reports | `report.py`, `formats.py`, `graph.py`, `overview.py`, `changes.py`, `privacy.py`, `evidence.py` |
| Graphical interface | `ui.py` (local server), `ui_app.py`, `ui_command.py`, `ui_data.py`, `ui_window.py`, `window.py`, `webui/` |
| Languages | `i18n.py`, `locale/` |

The search itself knows nothing of the terminal: it reports to a `Progress` object (`scan.py`).

To run the tests: `pip install -e ".[dev]"`, then `ruff check .` and `pytest`.

## Responsible use

**The same name does not mean the same person.** Check every result yourself. Use OsintPeek for your own digital footprint, or for research and security work that you have a legal basis or permission for, and never to harass, stalk or expose people. Reports are personal data: keep them safe and delete them when you no longer need them. Details: [RESPONSIBLE_USE.md](https://github.com/aynmen/osintpeek/blob/main/RESPONSIBLE_USE.md).

## License

OsintPeek is under the [MIT License](https://github.com/aynmen/osintpeek/blob/main/LICENSE). Other parts keep their own licenses: the site lists of WhatsMyName (CC BY-SA 4.0), Sherlock and Maigret (MIT), the map by Natural Earth (public domain) and the list of cities by [GeoNames](https://www.geonames.org) (CC BY 4.0, shortened). Names of countries come from the Unicode CLDR (Unicode License v3). The Windows installer also contains Python, Qt for Python (LGPL v3), Chromium and the Python libraries; their license texts are installed with the program.
