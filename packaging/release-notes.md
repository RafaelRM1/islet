Islet shows your Claude Code, Codex and OpenCode sessions in a small island at the top of the screen, and lets
you answer them from there.

**Windows 11:** download `IsletSetup.exe`. It needs no Python and no administrator rights.
[Guia em português](https://github.com/RafaelRM1/islet/blob/main/README.windows.md).

**Linux Mint:** get the source code below and run `./install.sh`.

### New since 0.5.3 (Windows)

- Click what is playing to bring its browser tab or app forward. The tab is found by its title, even behind others.
- Choose the icons in the row: a new installation starts with Claude, WhatsApp and Discord, and the + button adds or
  removes apps from your Start menu, up to eight.
- Lines split the island into blocks: sessions, messages, icons, player and system.
- Typing your own answer to a multiple-choice question from Claude works again.

### Also since 0.4.0

- Talk to Gemini on the island with your own Google API key. On Google's free plan, what you write may be used to
  improve its products and read by people, so do not send anything private.
- Messages stay on the island until you close, open or answer them, in memory only. A small X closes a notification, a
  message or a session.

### Please read first

- `IsletSetup.exe` is **not signed yet**. Windows may warn about it, and with Smart App Control on it may refuse
  to run it. Do not turn that protection off for Islet. See the
  [code signing policy](https://github.com/RafaelRM1/islet/blob/main/CODE_SIGNING.md).
- To check your download, compare `Get-FileHash IsletSetup.exe` with `IsletSetup.exe.sha256`.
- Early version. Not tested yet: real Codex on Windows, and the iPhone and WireGuard on Windows.
