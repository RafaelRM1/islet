# Islet

A Dynamic Island for Linux Mint and Windows 11 that keeps an eye on Claude Code, Codex and OpenCode. It shows
what each session is doing, lets you allow or deny permission requests from the desktop or your
iPhone, and has a system monitor, clock, weather and now playing.

Everything runs on your computer. There is no account and no server of ours.

**Windows 11: [guia de instalação em português](README.windows.md)**, also for installing on other computers.

## Install

**Linux Mint**

```bash
./install.sh
```

It lists every file it will touch and asks first. Then start **Islet** from the menu, or run `islet`.

**Windows 11**

Run `IsletSetup.exe` and choose which agents to connect. It needs no Python and no administrator
rights, and installs for your user only. Claude Code, Codex and OpenCode must run directly on
Windows, not inside WSL. [Building the installer](#building-the-windows-installer) is one command.

The installer is not signed yet, so Windows may warn about it or, with Smart App Control on, refuse to
run it or parts of Islet. See the [code signing policy](CODE_SIGNING.md).

**Codex needs one more step.** It only runs hooks you have trusted: open Codex, type `/hooks`,
and trust the Islet entries. Sessions that were already open may need a restart.

| Command | What it does |
| --- | --- |
| `islet` | Start the island |
| `islet demo` | Send sample sessions to the running island |
| `islet doctor` | Show what is installed and connected |
| `islet wireguard` | Create a private tunnel for the iPhone |
| `islet uninstall` | Disconnect the agents and remove everything. On Windows, use Settings, Apps instead |
| `islet quit` | Close the island (Windows) |

On Linux, the packages it uses (`python3-gi`, `python3-psutil`, `python3-qrcode`, `python3-cryptography`,
`gir1.2-webkit2-4.1`) are checked by the installer, which prints the `apt` line if one is missing. The row of apps also uses `gir1.2-wnck-3.0`, if installed, to go back to the last app and to bring an open app forward.

## What the states mean

| State | When |
| --- | --- |
| Working | A turn is running, or it left background agents running |
| Waiting for you | The agent asked a question, has a plan to review, or ended its turn with a question |
| Needs permission | It is blocked until you allow or deny something |
| Finished | The turn ended. The time shown is how long the turn took |
| Error | The turn failed, for example on a rate limit |
| Ready | Open, but nothing is running (also after you interrupt it) |

Click a session to see its whole last message. The X hides it until something new happens in it. On Windows, click the
message again to bring that agent's app or terminal forward.

The closed island is stuck to the top edge of the screen, like a notch, and opens when the cursor rests on it
for a moment; it closes when the cursor leaves. A request from an agent shows in the pill instead of opening it.
In Settings (the sliders at the top right of the open island), turn off "Stick to the top edge" to have it sit
34 pixels lower, clear of browser tabs; set `"top"` (pixels) in `config.json` to change that distance.

On Windows, Ctrl+Alt+I from any program slides the island up out of the screen, where it takes no clicks, and
again brings it back. If another program has that shortcut, Settings says so.

With more than one screen, the sliders at the top right of the open island show them as they stand on your desk:
click one to move the island there. Islet remembers it, and uses the main screen while that one is not connected.

## Writing to Claude Code

When a Claude Code turn ends, open its session on the island, write, and press Enter. The session
wakes up and goes on. Its multiple-choice questions appear on the island with their options, and you
can pick one or write your own answer.

This uses a [background hook](https://code.claude.com/docs/en/hooks) that waits after each turn, so
Claude sees your text as a note from Islet and it does not show as a message you typed. Plans are still
reviewed in Claude Code itself. Codex and OpenCode have no such way in: reply in their own window.

## Answering permission requests

The island opens by itself with the full command, and every other option of the tool call.

- **Allow once** and **Deny** answer the agent. **Answer in terminal** hands the request back to
  the agent's own prompt.
- Long requests must be scrolled to the end before Allow unlocks.
- Buttons ignore clicks for the first 0.7 seconds, so a card that pops up under your cursor
  cannot take a click meant for something else.
- Invisible and text-reversing characters are spelled out, like `⟨U+202E⟩`.
- The island never takes keyboard focus for a request until you click a text box in it, so typing elsewhere cannot answer it.

With Claude Code and OpenCode the agent's own prompt stays available too, and the first answer
wins. Codex shows its prompt only after Islet lets go: click **Answer in terminal**, or wait 30
minutes. Change that under `hold_seconds` in `~/.config/islet/config.json`
(`%LOCALAPPDATA%\Islet\config\config.json` on Windows).

If Islet is not running, the agents behave as if it was not installed. It never allows anything
on its own.

## Discord servers and calls (Windows)

Between the row of apps and the player, the island can show your Discord servers. Click one to see its
channels: a text channel opens in Discord, and a voice channel joins the call. While you are in a call,
the island shows the channel, who is in it and who is speaking, with buttons for your microphone, your
sound and leaving.

Islet talks to the Discord app on this computer through its local RPC, as an application of your own:

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications).
2. On its OAuth2 page, copy the Client ID, reset and copy the Client Secret, and add `http://127.0.0.1` under
   Redirects.
3. Click Discord at the bottom of the island and paste both. Discord asks you once to allow Islet.

Without Discord's approval, only the application's owner and its testers (up to 50) can use it. Islet never
uses your account's token.

## iPhone

Phone access is off until you turn it on: open the island, choose **iPhone**, pick a network, then
**Pair a phone** and follow the steps there.

**On your Wi-Fi.** HTTPS with a certificate made on your computer. Safari shows a warning once
because no public authority signed it. It only runs on the network you enabled it on.

**From anywhere, with WireGuard.** An encrypted tunnel between the phone and this computer, with
no account:

```bash
islet wireguard
```

It writes the keys, shows a QR code for the WireGuard app, and prints the administrator commands to
turn it on. Away from home, the phone must be able to reach this computer, which usually means
forwarding UDP 51820 on your router and passing `--endpoint`. Tailscale also works if you already
use it, but it needs an account.

**If the phone cannot connect**, the firewall is the usual reason. When `ufw` is on, or on Windows,
the island shows the exact rule to add.

**Limits.** The phone updates live while the app is open. It gets no notifications while closed:
iOS only delivers those through Apple's push servers, which this app does not use.

A paired phone can approve commands on this computer, so pair only your own. Remove one on the
island under iPhone.

## How it connects to each agent

| Agent | Official integration | Where |
| --- | --- | --- |
| Claude Code | [Hooks](https://code.claude.com/docs/en/hooks) | `~/.claude/settings.json` |
| Codex | [Hooks](https://developers.openai.com/codex/hooks) | `~/.codex/hooks.json` |
| OpenCode 2.x, and 1.18.29+ | [Plugin](https://opencode.ai/docs/build/plugins/server) | `~/.config/opencode/plugins/islet.js` |

On Windows, `~` is your user folder (`%USERPROFILE%`). There the hook is a small native program,
`islet-hook.exe`, which Claude Code starts without a shell.

Your existing settings and hooks are kept, and the original file is saved once as
`*.before-islet`.

Claude Code has no hook for pressing Esc. Islet notices it by looking for the interruption in the
session's transcript, whose format is not guaranteed. If that ever changes, the session shows as
working until Claude Code reports that it is idle, about a minute later.

## Privacy and security

- Hooks talk to a Unix socket only your user can open. The socket accepts events but cannot answer
  requests. On Windows it is a named pipe with the same limits and a new random name at each start.
- The desktop side opens no network port. The phone server listens on one private address, on one
  network interface.
- Phones are paired with a single-use code that lasts five minutes. Their tokens are stored hashed.
- The local certificate authority is restricted to private addresses and this computer's `.local`
  name, so it cannot vouch for public websites.
- Sessions live in memory only. `~/.local/state/islet/decisions.log`
  (`%LOCALAPPDATA%\Islet\state` on Windows) records who allowed or denied which tool, without the
  command.
- WhatsApp, Discord and (on Windows) Gemini notifications appear only after you turn them on. They come from the
  notifications already on the computer, stay in memory and never go to the phone. On Windows, a reply is handed to
  the app through its own notification, only when you send it. On Linux, WhatsApp is read from Ferdium's
  notifications by watching the session bus, and a click opens the app to answer there.
- Islet makes three kinds of internet request, each only after you set it up. The weather goes to
  [Open-Meteo](https://open-meteo.com) with your city's coordinates rounded to about 1 km. On Windows, what
  you write to Gemini goes to Google with your own API key, which is stored encrypted. Google is asked not to
  store the conversation, but on its free plan it may use it to improve its products, and people may read it.
  Also on Windows, the Discord area exchanges its permission with discord.com, using your application's
  secret and a refresh token, both stored encrypted. Names of servers, channels and people stay in memory and
  never go to the phone.
- Programs running as your user, including an agent you let run freely, could tamper with Islet's
  files like any others of yours. Islet is a convenient place to answer, not a sandbox.

## Tests

```bash
python3 -m unittest discover tests            # store, hooks, phone server, TLS, installer
node --test tests/test_opencode_plugin.mjs    # OpenCode plugin against fake 1.x and 2.x hosts
python3 tests/island_smoke.py                 # opens the real island and presses its buttons
python3 tests/agents_e2e.py                   # real Claude Code and Codex against a fake local model
```

On Windows, use `python` from an environment with `packaging/windows/requirements.txt`, and first run
`powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1 -HookOnly`. The last test drives
only Claude Code there.

## Building the Windows installer

With Python 3.12 and [Inno Setup 6](https://jrsoftware.org/isinfo.php) installed:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
```

The result is `build\IsletSetup.exe`. Use `-Work C:\some\short\path` if the folder's path is long.

## What differs between the two systems

| | Linux | Windows |
| --- | --- | --- |
| Window | GTK and WebKitGTK (`island.py`) | Win32 and WebView2 (`island_windows.py`) |
| Hooks | Unix socket (`link_unix.py`) | Named pipe (`link_windows.py`) |
| Now playing | MPRIS (`media.py`) | Windows media sessions (`media_windows.py`) |
| Network | NetworkManager, Avahi, ufw (`network_linux.py`) | `network_windows.py` |
| WhatsApp and Discord messages | From desktop notifications on the session bus, WhatsApp through Ferdium, no replies (`messages_linux.py`) | From Windows notifications (`messages_windows.py`, `toast_windows.py`) |
| Row of app icons: last app, Claude, Gemini, WhatsApp, Discord, Duolingo | Apps from the menu, WhatsApp through Ferdium, windows with libwnck (`apps_linux.py`) | `apps_windows.py` |
| Clicking the player shows the page or app that plays | MPRIS Raise | UI Automation finds the browser tab (`playing_windows.py`) |
| Talking to Gemini on the island | No | `gemini.py`, `secret.py` |
| Discord servers, channels and calls | No | The Discord app's local RPC (`discord_rpc.py`) |
| Temperature | Shown | Not shown: Windows reserves it for administrators |

Everything else is shared.

## Code signing policy

Who builds and approves releases, what is signed and what the program sends: [CODE_SIGNING.md](CODE_SIGNING.md).

## License

[MIT](LICENSE). The Windows installer also carries Python, Microsoft's WebView2 libraries and the packages in
`packaging/windows/requirements.txt`, each under its own license.

Islet is an independent project, not affiliated with Anthropic, OpenAI, OpenCode, Google, WhatsApp, Discord or
Duolingo.
