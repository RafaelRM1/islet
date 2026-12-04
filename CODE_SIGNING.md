# Code signing policy

**Status: Islet's Windows programs are not signed yet.** This project intends to apply to the SignPath
Foundation, which signs open source software. If it accepts, this line will apply: *Free code signing
provided by [SignPath.io](https://signpath.io), certificate by
[SignPath Foundation](https://signpath.org).*

Until then, each release carries the SHA-256 of `IsletSetup.exe`, made by the same public build.

## What gets signed

Only programs built from this repository: `islet.exe`, `isletw.exe`, `islet-hook.exe`, `IsletSetup.exe` and
its uninstaller. Third-party files inside the installer keep the signatures of their own publishers.

Releases are built by [GitHub Actions](.github/workflows/ci.yml) from a tagged commit, never on someone's
computer. Every signing request is approved by hand.

## Roles

| Role | Who |
| --- | --- |
| Author, reviewer and approver | [RafaelRM1](https://github.com/RafaelRM1) |

Changes by anyone else are reviewed before they are merged. Accounts with access use multi-factor
authentication.

## Privacy

This program will not transfer any information to other networked systems unless specifically requested by the
user or the person installing or operating it. In particular:

- Weather is asked from [Open-Meteo](https://open-meteo.com/en/terms) only after you set a city, which sends
  its approximate coordinates.
- Your iPhone can connect only after you turn that on and pair it, over your own network or tunnel.
- What you write to Gemini goes to Google only after you save your own API key and press Send, under
  [Google's terms](https://aistudio.google.com/docs/terms).
- WhatsApp, Discord and Gemini notifications are read only after you turn that on, and stay in memory. A reply goes
  out only when you send it, through the WhatsApp app itself.

More in [Privacy and security](README.md#privacy-and-security).

## What the installer changes

It installs for one user, lists the agents it will connect, and lets you choose them. Everything it changes is
listed in [README.windows.md](README.windows.md) and undone by its uninstaller.

## Reporting a problem

Open an [issue](https://github.com/RafaelRM1/islet/issues) if a signed file looks wrong or does something it
should not.
