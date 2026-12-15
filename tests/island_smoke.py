"""Opens the real island for a few seconds and presses its buttons from inside the page.

Run: python3 tests/island_smoke.py [folder for screenshots]
"""
import base64
import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox  # noqa: E402

TMP = sandbox.create("islet-ui-")
from islet import demo  # noqa: E402

if sandbox.WINDOWS:
    from islet import island_windows as island
else:
    from islet import island
    from gi.repository import Gdk, GLib, Gtk
from islet.hub import Hub  # noqa: E402

shots = Path(sys.argv[1]) if len(sys.argv) > 1 else None
hub = Hub()
hub.start()
win = island.Island(hub)
shapes = []
original = win._shape
win._shape = lambda rect: (shapes.append(rect), original(rect))
failures = []


def js(code):
    """Evaluate in the page from the test thread and return the JSON result."""
    done, out = threading.Event(), []
    if sandbox.WINDOWS:
        win._later(win._evaluate, f"(() => {{ {code} }})() ?? null", lambda value: (out.append(value), done.set()))
        done.wait(5)
        return out[0] if out else "timeout"

    def finish(view, result):
        try:
            out.append(json.loads(view.evaluate_javascript_finish(result).to_string()))
        except GLib.Error as e:
            out.append(f"JS error: {e.message}")
        done.set()
    GLib.idle_add(lambda: win.view.evaluate_javascript(f"JSON.stringify((() => {{ {code} }})() ?? null)", -1, None, None, None, finish) and False)
    done.wait(5)
    return out[0] if out else "timeout"


def check(name, ok, detail=""):
    print("PASS" if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failures.append(name)


def shot(name):
    if not shots:
        return
    if sandbox.WINDOWS:
        from ctypes import byref, windll, wintypes
        r = wintypes.RECT()
        windll.user32.GetWindowRect(wintypes.HWND(win.hwnd), byref(r))
        code = (f"$ErrorActionPreference = 'Stop'; Add-Type -AssemblyName System.Drawing; $b = New-Object Drawing.Bitmap {r.right - r.left}, {r.bottom - r.top}; "
                f"$g = [Drawing.Graphics]::FromImage($b); $g.CopyFromScreen({r.left}, {r.top}, 0, 0, $b.Size); $b.Save('{(shots / name).resolve()}.png')")
        subprocess.run(["powershell", "-NoProfile", "-Command", code], check=True)
        return
    done = threading.Event()

    def take():
        w = win.get_window()
        Gdk.pixbuf_get_from_window(w, 0, 0, w.get_width(), w.get_height()).savev(str(shots / f"{name}.png"), "png", [], [])
        done.set()
    GLib.idle_add(take)
    done.wait(5)


def ask(command):
    out = {}
    cwd = "/home/demo/api-server"

    def go():
        out["reply"] = demo.hook("claude", "d1", "PermissionRequest", cwd, wait=True, tool_name="Bash", tool_input={"command": command})
    t = threading.Thread(target=go)
    t.start()
    return t, out


BUTTONS = "const b = [...document.querySelectorAll('.ask .buttons button')]; return b.map(x => [x.textContent, x.disabled])"


def check_player():
    played = []
    hub.media.read = lambda: {"title": "Um vídeo", "artist": "Um canal", "playing": True, "next": False, "previous": False, "art": None, "canOpen": True}
    hub.media.open = lambda: played.append("open")
    hub.kick.set()
    time.sleep(2.5)
    home()
    lines = js("const line = (e, side) => getComputedStyle(e)['border' + side + 'Width'];"
               "return [line(document.getElementById('apps'), 'Top'), line(document.getElementById('media'), 'Bottom'), line(document.getElementById('widgets'), 'Top')]")
    check("lines above and below the icons, and below the player", lines == ["1px", "1px", "1px"], lines)
    shot("player")
    js("document.querySelector('#media .source').click()")
    time.sleep(0.6)
    check("clicking the player shows where it plays", played == ["open"] and js("return document.getElementById('island').dataset.mode") == "compact", played)


def check_apps():
    from islet import apps_windows, windows
    did = []
    sample = apps_windows.icon("Claude_pzs8sxrjxfjjc!Claude") or apps_windows.png(1, 1, b"\xff" * 4)
    apps_windows.icon = lambda app_id: sample  # every app counts as installed here
    store = [{"id": i, "name": n} for i, n in (("Claude_pzs8sxrjxfjjc!Claude", "Claude"), ("com.google.gemini.windows", "Gemini"), ("5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", "WhatsApp"),
             ("com.squirrel.Discord.Discord", "Discord"), ("D5EA27B7.Duolingo-LearnLanguagesforFree_yx6k7tf7xvsea!App", "Duolingo"), ("Notes.App!App", "Notes"))]
    apps_windows.installed = lambda: store
    hub.config.data.pop("apps", None)
    win._later(win._load_row)
    win._later(lambda: win._call("apps", win._public_row()))
    time.sleep(0.6)
    home()
    keys = "return [...document.querySelectorAll('#apps button')].map(b => b.getAttribute('aria-label'))"
    check("a new installation has Claude, WhatsApp and Discord", js(keys) == ["Go back to the last app", "Open Claude", "Open WhatsApp", "Open Discord", "Choose the apps in this row"], js(keys))
    js("document.querySelector('#apps .add').click()")
    time.sleep(2)
    view = "return document.getElementById('apps-view').innerText"
    check("the + lists the installed apps", "Duolingo" in js(view) and "Notes" in js(view), js(view)[:200])
    js("const i = document.querySelector('#apps-view input'); i.value = 'duo'; i.dispatchEvent(new Event('input'))")
    time.sleep(0.3)
    check("search narrows the list", js("return [...document.querySelectorAll('.others .pick span')].map(s => s.textContent)") == ["Duolingo"])
    js("document.querySelector('.others .pick .soft').click()")
    time.sleep(0.6)
    js("const i = document.querySelector('#apps-view input'); i.value = 'gem'; i.dispatchEvent(new Event('input'))")
    time.sleep(0.3)
    js("document.querySelector('.others .pick .soft').click()")
    time.sleep(0.6)
    check("added apps are kept", [a["name"] for a in hub.config.get("apps")] == ["Claude", "WhatsApp", "Discord", "Duolingo", "Gemini"], hub.config.get("apps"))
    shot("picker")
    js("[...document.querySelectorAll('#apps-view .pick')].find(p => p.textContent.startsWith('Discord')).querySelector('.soft').click()")
    time.sleep(0.6)
    check("Remove takes one out", [a["name"] for a in hub.config.get("apps")] == ["Claude", "WhatsApp", "Duolingo", "Gemini"])
    js("const i = document.querySelector('#apps-view input'); i.value = 'disc'; i.dispatchEvent(new Event('input'))")
    time.sleep(0.3)
    js("document.querySelector('.others .pick .soft').click()")
    time.sleep(0.6)
    js("document.getElementById('back').click()")
    time.sleep(0.4)
    apps_windows.launch, windows.show_window = did.append, lambda hwnd: did.append("back")
    apps_windows.previous_window = lambda current: 1
    real, windows.show_process = windows.show_process, lambda pid: False
    buttons = "document.querySelectorAll('#apps button')"
    for i in range(js(f"return {buttons}.length") - 1):
        if js("return document.getElementById('island').dataset.mode") != "open":
            js("document.getElementById('pill').click()")
            time.sleep(0.3)
            js("if (document.getElementById('apps').offsetParent === null) document.getElementById('back').click()")
            time.sleep(0.2)
        if i == 0:
            check("app icons load and carry no text", js(f"return [...{buttons}].every(b => !b.textContent && !b.title && [...b.querySelectorAll('img')].every(x => x.naturalWidth > 0))"))
            r = js("const r = document.getElementById('apps'), b = [...r.children].map(x => x.getBoundingClientRect()), p = document.getElementById('island').getBoundingClientRect();"
                   "return [b[0].left - p.left, p.right - b.at(-1).right]")
            check("they are centred", abs(r[0] - r[1]) <= 1, r)
            shot("apps")
        js(f"{buttons}[{i}].click()")
        time.sleep(0.5)
    check("each icon does its own thing", did == ["back", *(a["id"] for a in win.row if a["key"] != "gemini")], did)
    windows.show_process = real


def check_apps_linux():
    from islet import apps_linux
    did = []
    # A real icon when the machine has one; the CI runner has none of these apps, so a 1x1 PNG stands in.
    sample = (apps_linux.icon(apps_linux.FERDIUM) or apps_linux.icon("org.gnome.Terminal.desktop")
              or base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="))
    apps_linux.icon = lambda app_id: sample  # every app counts as installed here
    store = [{"id": i, "name": n} for i, n in (("com.anthropic.Claude.desktop", "Claude"), (apps_linux.WHATSAPP, "WhatsApp"),
             ("discord.desktop", "Discord"), ("org.ferdium.Ferdium.desktop", "Ferdium"), ("notes.desktop", "Notes"))]
    apps_linux.installed = lambda: store
    apps_linux.launch, apps_linux.go_back = did.append, lambda: did.append("back")
    hub.config.data.pop("apps", None)
    win._later(win._load_row)
    win._later(lambda: win._call("apps", win._public_row()))
    time.sleep(0.6)
    home()
    keys = "return [...document.querySelectorAll('#apps button')].map(b => b.getAttribute('aria-label'))"
    check("Linux: a new installation has Claude, WhatsApp and Discord", js(keys) == ["Go back to the last app", "Open Claude", "Open WhatsApp", "Open Discord", "Choose the apps in this row"], js(keys))
    shot("apps")
    js("document.querySelector('#apps .add').click()")
    time.sleep(0.6)
    js("const i = document.querySelector('#apps-view input'); i.value = 'not'; i.dispatchEvent(new Event('input'))")
    time.sleep(0.3)
    js("document.querySelector('.others .pick .soft').click()")
    time.sleep(0.6)
    check("Linux: added apps are kept", [a["name"] for a in hub.config.get("apps")] == ["Claude", "WhatsApp", "Discord", "Notes"], hub.config.get("apps"))
    shot("picker")
    js("document.getElementById('back').click()")
    time.sleep(0.4)
    buttons = "document.querySelectorAll('#apps button')"
    for i in range(js(f"return {buttons}.length") - 1):
        if js("return document.getElementById('island').dataset.mode") != "open":
            js("document.getElementById('pill').click()")
            time.sleep(0.3)
            js("if (document.getElementById('apps').offsetParent === null) document.getElementById('back').click()")
            time.sleep(0.2)
        js(f"{buttons}[{i}].click()")
        time.sleep(0.5)
    check("Linux: WhatsApp opens through Ferdium and each icon does its own thing", did == ["back", *(a["id"] for a in win.row)] and apps_linux.WHATSAPP in did, did)


def check_messages_linux():
    from islet import apps_linux
    copied, launched = [], []
    win._copy = copied.append  # never the real clipboard
    apps_linux.launch = launched.append
    talk = "return document.getElementById('talk-view').textContent"
    mode = "return document.getElementById('island').dataset.mode"
    hub.messages.turn(True)
    time.sleep(0.5)
    hub.messages.add("whatsapp", "Ana", "Almoço hoje?")
    time.sleep(1)
    check("Linux: a new message shows in the pill", "Almoço hoje?" in js("return document.getElementById('pill-text').textContent"))
    js("document.getElementById('pill').click()")
    time.sleep(0.4)
    check("Linux: it offers to copy the reply and open WhatsApp", "Copy and open WhatsApp" in js(talk), js(talk))
    shot("talk-linux")
    js("document.querySelector('#talk-view .bubble').click()")
    time.sleep(0.5)
    check("Linux: clicking the message again opens WhatsApp", launched == [apps_linux.WHATSAPP] and js(mode) == "compact", launched)
    launched.clear()
    hub.messages.add("whatsapp", "Ana", "Almoço hoje? 2")
    time.sleep(1)
    js("document.getElementById('pill').click()")
    time.sleep(0.4)
    js("const b = document.querySelector('#talk-view textarea'); b.value = 'Já vou'; b.dispatchEvent(new Event('input')); document.getElementById('talk-view').requestSubmit()")
    time.sleep(1)
    check("Linux: the reply is copied and WhatsApp opens in Ferdium", copied == ["Já vou"] and launched == [apps_linux.WHATSAPP] and js(mode) == "compact", (copied, launched))
    check("Linux: the message is gone after", hub.messages.state["items"] == [], hub.messages.state["items"])
    hub.messages.turn(False)


def check_gemini():
    from islet import gemini
    sent = []

    def call(key, path, body=None):
        sent.append((key, path, body))
        time.sleep(0.8)
        return {"steps": [{"type": "model_output", "content": [{"type": "text", "text": "Doze, <b>claro</b>."}]}]} if body else {"models": []}
    gemini._call = call
    page = "return document.getElementById('gemini-view').textContent"
    write = "const b = document.querySelector('#gemini-view textarea, #gemini-view input'); b.value = %s; b.dispatchEvent(new Event('input')); document.getElementById('gemini-view').requestSubmit()"
    js("document.getElementById('pill').click()")
    time.sleep(0.4)
    js("document.querySelector('#apps button[aria-label=\\'Talk to Gemini\\']').click()")
    time.sleep(0.4)
    check("Gemini first asks for a key and warns about privacy", "people may read them" in js(page), js(page))
    shot("gemini-key")
    js(write % ("'" + "k" * 40 + "'"))
    time.sleep(1.6)
    check("with a key there is a conversation", js("return !!document.querySelector('#gemini-view textarea')"), js(page))
    js(write % "'Quanto é 3 x 4?'")
    time.sleep(0.4)
    check("it shows that Gemini is thinking", "Thinking" in js(page))
    time.sleep(1)
    check("the answer appears as plain text", "Doze, <b>claro</b>." in js(page) and js("return document.querySelectorAll('.turns b').length") == 0, js(page))
    shot("gemini-chat")
    js(write % "'E 3 x 5?'")
    js("document.getElementById('back').click(); document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))")
    time.sleep(1.6)
    check("an answer that comes later shows in the pill", js("return document.getElementById('pill-text').textContent").startswith("Gemini  Doze"), js("return document.getElementById('pill-text').textContent"))
    js("document.getElementById('pill').click()")
    time.sleep(0.4)
    check("and opens the conversation", js("return document.querySelectorAll('.turns div').length") == 4)
    js("[...document.querySelectorAll('#gemini-view button')].find(b => b.textContent === 'Remove my key').click()")
    time.sleep(0.5)
    check("removing the key ends it", not hub.gemini.path.exists() and "Paste" in js("return document.querySelector('#gemini-view input').placeholder"))
    js("document.getElementById('back').click(); document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))")
    time.sleep(0.4)


def check_settings():
    main = {"id": "main", "primary": True, "rect": [0, 0, 1920, 1080], "work": [0, 0, 1920, 1032]}
    side = {"id": "side", "primary": False, "rect": [1920, 0, 1366, 768], "work": [1920, 0, 1366, 720]}
    real_screens, real_place, placed = win.screens, win.place, []
    win.screens, win.place = (lambda: [main, side]), (lambda: placed.append(win.screen()["id"]))
    home()
    js("document.getElementById('settings').click()")
    time.sleep(0.8)
    screens = "return [...document.querySelectorAll('#settings-view .screen')].map(b => [b.querySelector('strong').textContent, b.getAttribute('aria-pressed'), b.offsetWidth > b.offsetHeight])"
    check("the gear opens the settings with the screens as they stand", js(screens) == [["Screen 1", "true", True], ["Screen 2", "false", True]]
          and js("const [a, b] = document.querySelectorAll('#settings-view .screen'); return a.offsetLeft < b.offsetLeft && a.offsetHeight > b.offsetHeight"), js(screens))
    shot("settings")
    js("document.querySelectorAll('#settings-view .screen')[1].click()")
    time.sleep(0.6)
    check("clicking a screen moves the island there and remembers it", placed == ["side"] and hub.config.get("screen") == "side"
          and js(screens)[1][1] == "true", (placed, js(screens)))
    switch = "return document.querySelector('#settings-view .switch').getAttribute('aria-checked')"
    check("the island is stuck to the top edge to begin with", js(switch) == "true" and win.top() == 0, js(switch))
    js("document.querySelector('#settings-view .switch').click()")
    time.sleep(0.5)
    check("turning that off puts it a little lower, as before", js(switch) == "false" and hub.config.get("edge") is False and win.top() == 34
          and not js("return document.documentElement.classList.contains('edge')") and len(placed) == 2, (js(switch), placed))
    js("document.querySelector('#settings-view .switch').click()")
    time.sleep(0.5)
    check("and back on", js(switch) == "true" and win.top() == 0 and js("return document.documentElement.classList.contains('edge')"))
    hub.config.set("screen", None)
    win.screens, win.place = real_screens, real_place
    js("document.getElementById('settings').click()")
    time.sleep(0.3)
    check("the gear again goes back", js("return document.getElementById('home').hidden") is False)


def check_hiding():
    gone = "return [document.getElementById('island').classList.contains('gone'), document.getElementById('island').dataset.mode]"
    home()
    if sandbox.WINDOWS:  # the shortcut reaches the window as WM_HOTKEY
        island._u.PostMessageW(win.hwnd, island.WM_HOTKEY, island.HOTKEY_ID, 0)
    else:
        win._later(win.toggle_gone)
    time.sleep(0.8)
    check("the shortcut slides the island up out of the screen, closed", js(gone) == [True, "compact"] and shapes[-1] == [0, 0, 0, 0], (js(gone), shapes[-1:]))
    js("document.getElementById('island').dispatchEvent(new MouseEvent('mouseenter'))")
    time.sleep(0.5)
    check("away, a cursor does not open it", js(gone) == [True, "compact"])
    box = "const r = document.getElementById('island'); return [r.offsetLeft, r.offsetTop, r.offsetWidth, r.offsetHeight]"
    win._later(win.toggle_gone)
    time.sleep(0.8)
    check("pressed again, it comes back, and the window shows it where it is", js(gone) == [False, "compact"] and shapes[-1] == js(box), (js(gone), shapes[-1:], js(box)))
    for i in range(6):  # quickly, many times: it always ends where it should
        win._later(win.toggle_gone)
        time.sleep(0.12 if i % 2 else 0.5)
    time.sleep(0.8)
    check("pressed many times, quickly, it ends up shown where it is", js(gone) == [False, "compact"] and shapes[-1] == js(box), (js(gone), shapes[-1:], js(box)))
    shot("back")
    if sandbox.WINDOWS:
        home()
        js("document.getElementById('settings').click()")
        time.sleep(0.6)
        text = js("return document.getElementById('settings-view').textContent")
        check("Settings tells the shortcut, or that another program has it", "Ctrl+Alt+I" in text, text)
        js("document.getElementById('settings').click()")
    away()


def check_discord():
    from fake_discord import FakeDiscord
    from islet import discord_rpc
    app, opened = FakeDiscord(), []
    app.channels["11"][1:1] = [{"id": str(100 + i), "name": f"canal-{i}", "type": 0} for i in range(14)]  # enough to scroll
    app.rooms["22"] = [{"user": {"id": "7", "username": "caio"}, "voice_state": {"self_mute": True}}]
    hub.discord.transport = app
    discord_rpc.exchange = lambda cid, secret, form: {"access_token": "a", "refresh_token": "r"}
    discord_rpc.open_link = opened.append
    area = "return document.getElementById('discord').textContent"
    home()
    js("document.getElementById('discord-settings').click()")
    time.sleep(0.4)
    check("Discord asks for the application first", "Developer Portal" in js("return document.getElementById('discord-view').textContent"))
    shot("discord-setup")
    js("const [i, s] = document.querySelectorAll('#discord-view input'); i.value = '1578885255295795253'; s.value = '" + "s" * 32 + "'; document.getElementById('discord-view').requestSubmit()")
    time.sleep(1.2)
    home()
    guilds = "return [...document.querySelectorAll('#discord .guild')].map(b => [b.textContent, b.title])"
    check("Discord shows the servers between the icons and the player", js(guilds) == [["CD", "Clube dos Campeões"], ["BT", "<b>The Boys</b>"]]
          and js("const d = document.getElementById('discord'); return d.previousElementSibling.id === 'apps' && d.nextElementSibling.id === 'widgets'"), js(guilds))
    check("server names stay text", js("return document.querySelectorAll('#discord b').length") == 0)
    js("document.querySelector('#discord .guild').click()")
    time.sleep(0.6)
    channels = "return [...document.querySelectorAll('#discord .channel')].map(b => b.textContent)"
    check("a server shows its channels", js(channels) == ["geral", *(f"canal-{i}" for i in range(14)), "avisos", "Sala"], js(channels))
    room = "return [...document.querySelectorAll('#discord .voice .member .name')].map(p => p.textContent)"
    check("who is in a voice channel shows under it", js(room) == ["caio"] and js("return document.querySelectorAll('#discord .member svg mask').length") == 1, js(room))
    js("const c = document.querySelector('#discord .channels'); c.scrollTop = 1e6; c.mark = 1")
    time.sleep(0.3)
    bottom = js("return document.querySelector('#discord .channels').scrollTop")
    check("the channels scroll", bottom > 50, bottom)
    js("[...document.querySelectorAll('#discord .channel')].find(b => b.textContent === 'Sala').click()")
    time.sleep(0.8)
    check("joining a voice channel shows the call", "Sala" in js("return document.querySelector('#discord .call')?.textContent ?? ''")
          and js("return [...document.querySelectorAll('#discord .who')].map(p => p.textContent)") == ["Ana", "Bia"], js(area))
    app.emit("SPEAKING_START", {"user_id": "2"})
    time.sleep(0.6)
    check("who is speaking stands out", js("return [...document.querySelectorAll('#discord .who.speaking')].map(p => p.textContent)") == ["Bia"]
          and js("return [...document.querySelectorAll('#discord .member.speaking .name')].map(p => p.textContent)") == ["Bia"])
    check("someone speaking does not rebuild the list or move its scroll", js("const c = document.querySelector('#discord .channels'); return [c.mark, c.scrollTop]") == [1, bottom],
          js("const c = document.querySelector('#discord .channels'); return [c.mark, c.scrollTop]"))
    shot("discord-call")
    js("document.querySelector('#discord .round[aria-pressed]').click()")
    time.sleep(0.6)
    check("the microphone button mutes", {"mute": True} in [x["args"] for op, x in app.sent if op == 1 and x["cmd"] == "SET_VOICE_SETTINGS"]
          and js("return document.querySelector('#discord .round[aria-pressed]').getAttribute('aria-pressed')") == "true")
    pressed = "return [...document.querySelectorAll('#discord .round[aria-pressed]')].map(b => b.getAttribute('aria-pressed'))"
    js("document.querySelectorAll('#discord .round[aria-pressed]')[1].click()")
    time.sleep(0.6)
    check("turning the sound off mutes the microphone too, as in Discord", js(pressed) == ["true", "true"] and js("return document.querySelectorAll('#discord .round.on mask').length") == 2, js(pressed))
    shot("discord-muted")
    js("document.querySelectorAll('#discord .round[aria-pressed]')[1].click()")
    time.sleep(0.6)
    check("turning it on again brings back the microphone as it was", js(pressed) == ["true", "false"], js(pressed))
    js("document.querySelector('#discord .leave').click()")
    time.sleep(0.8)
    check("leaving ends the call here", js("return document.querySelector('#discord .call').hidden"), js(area))
    js("document.querySelector('#discord .channel').click()")
    time.sleep(0.5)
    check("a text channel opens in Discord", opened == ["discord://-/channels/11/21"], opened)
    app.running = False
    time.sleep(0.8)
    home()
    check("without the Discord app it says so", "Open the Discord app" in js(area), js(area))
    hub.discord.turn(False)
    time.sleep(0.4)
    check("hidden when turned off", js("return document.getElementById('discord').hidden"))


def away():
    """The cursor leaves the island, which closes after a moment."""
    js("document.getElementById('island').dispatchEvent(new MouseEvent('mouseleave'))")
    time.sleep(1)


def home():
    """Show the lists, with the cursor on the island as a person's would be. It closes when no cursor is on it, and they are only drawn while open."""
    js("document.getElementById('island').dispatchEvent(new MouseEvent('mouseenter'))")
    for _ in range(3):
        where = js("return [document.getElementById('island').dataset.mode, document.getElementById('home').hidden]")
        if where == ["open", False]:
            return
        js("document.getElementById('pill').click()" if where[0] != "open" else "document.getElementById('back').click()")
        time.sleep(0.4)


def check_messages():
    from islet import messages_windows
    from islet.toast_windows import Target
    rows, opened, sent = [(1, "com.squirrel.Discord.Discord", ["Old", "from before"], time.time() - 60)], [], []
    away()  # a message arrives while the island is closed
    hub.messages._target = lambda key, app: Target(app, reply="r", box="b") if "WhatsApp" in app else Target(app)
    hub.messages.reply = lambda mid, text: sent.append((mid[:2], text))
    win._copy = lambda text: opened.append(text)
    talk = "return document.getElementById('talk-view').textContent"
    mode = "return document.getElementById('island').dataset.mode"
    write = "const b = document.querySelector('#talk-view textarea'); b.value = %s; b.dispatchEvent(new Event('input')); document.getElementById('talk-view').requestSubmit()"
    messages_windows.quiet = lambda: False
    hub.messages._fetch = lambda: list(rows)
    hub.messages.open = lambda mid: opened.append(mid[:2])
    closed, dismiss = [], hub.messages.dismiss
    messages_windows.UserNotificationListener = mock.MagicMock()  # never the real notifications
    hub.messages.dismiss = lambda mid: (closed.append(mid[:2]), dismiss(mid))
    shown = "const b = document.getElementById('pill-close'); return !b.hidden && b.getBoundingClientRect().width"
    pill = "return document.getElementById('pill-text').textContent"
    hub.messages.turn(True)
    time.sleep(1.5)
    check("messages from before are not announced", "Old" not in js(pill), js(pill))
    rows.append((2, "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", ["Ana", "Almoço hoje? <b>oi</b>"], time.time()))
    time.sleep(2)
    check("a new message shows in the pill", js(pill) == "Ana  Almoço hoje? <b>oi</b>", js(pill))
    check("a message does not take the keyboard", island._u.GetForegroundWindow() != win.hwnd)
    check("it has a small X", js(shown) == 20, js(shown))
    shot("message")
    js("document.getElementById('pill').click()")
    time.sleep(0.3)
    check("clicking it shows the message and a reply box", "Almoço hoje? <b>oi</b>" in js(talk) and js("return !document.querySelector('#talk-view .field').hidden") and not opened, js(talk))
    shot("talk")
    js("window.dispatchEvent(new Event('blur')); document.documentElement.dispatchEvent(new MouseEvent('mouseleave'))")
    time.sleep(1.2)
    check("an open message stays when you go elsewhere", js(mode) == "open" and js("return !document.getElementById('talk-view').hidden"))
    js("document.querySelector('#talk-view .bubble').click()")
    time.sleep(0.5)
    check("clicking again opens the app", opened == ["2-"] and js(mode) == "compact", opened)
    js("document.getElementById('pill').click()")
    time.sleep(0.5)
    js("document.querySelectorAll('#messages .session')[0].click()")
    time.sleep(0.3)
    js(write % "'Já vou'")
    time.sleep(0.5)
    check("the reply goes to WhatsApp", sent == [("2-", "Já vou")] and js(mode) == "compact", sent)
    js("document.getElementById('pill').click()")
    time.sleep(0.5)
    js("document.querySelectorAll('#messages .session')[1].click()")
    time.sleep(0.3)
    check("Discord says what will happen", "paste it" in js(talk), js(talk))
    shot("talk-discord")
    js(write % "'oi'")
    time.sleep(0.5)
    check("Discord gets a copy and opens", opened[1:] == ["oi", "1-"], opened)
    js("document.getElementById('pill').click()")
    time.sleep(0.6)
    check("recent messages are listed", js("return document.querySelectorAll('#messages .session').length") == 2)
    shot("messages")
    js("document.querySelectorAll('#messages .close')[1].click()")
    time.sleep(1.5)
    home()
    check("the X in the list closes one message", closed == ["1-"] and js("return document.querySelectorAll('#messages .session').length") == 1, closed)
    js("document.querySelector('#messages .session').click()")
    time.sleep(0.4)
    js("document.querySelector('#talk-view .close').click()")
    time.sleep(1.5)
    check("the X of an open message closes it", closed == ["1-", "2-"] and js(mode) == "compact", closed)
    rows.append((3, "com.squirrel.Discord.Discord", ["Bia", "nova"], time.time()))
    time.sleep(2)
    before = js(pill)
    js("document.getElementById('pill-close').click()")
    time.sleep(0.5)
    check("the X in the pill closes it without opening the island", before.startswith("Bia") and closed[-1] == "3-" and "Bia" not in js(pill) and js(mode) == "compact", [before, closed, js(pill)])
    js("document.getElementById('pill').click()")
    time.sleep(0.5)
    rows.append((4, "com.squirrel.Discord.Discord", ["Caio", "lida"], time.time()))
    time.sleep(1.5)
    rows.clear()
    time.sleep(1.5)
    home()
    check("a line separates sessions from messages", js("return getComputedStyle(document.getElementById('messages')).borderTopWidth") == "1px")
    check("a message stays after its notification is gone", "Caio" in js("return document.getElementById('messages').textContent"))
    shot("kept")
    count = "return document.querySelectorAll('#sessions .session').length"
    n = js(count)
    js("document.querySelector('#sessions .close').click()")
    time.sleep(0.4)
    home()
    check("the X of a session hides it", js(count) == n - 1, [n, js(count)])
    demo.hook("claude", "d1", "UserPromptSubmit", "/home/demo/api-server", prompt="again")
    demo.hook("claude", "d9", "UserPromptSubmit", "/home/demo/site", prompt="again")
    time.sleep(0.6)
    home()
    for _ in range(20):  # the open island adds it to the list as it comes
        if js(count) == n:
            break
        time.sleep(0.1)
    check("it comes back when something happens", js(count) == n, [n, js(count), js(mode), js("return document.getElementById('sessions').textContent")])
    js("document.getElementById('chats').click()")
    time.sleep(0.4)
    shot("messages-settings")
    js("document.querySelector('#chats-view .soft').click()")
    time.sleep(0.8)
    check("one click does not turn messages off", hub.config.get("messages") == {"on": True} and "Click again" in js("return document.getElementById('chats-view').textContent"))
    shot("turn-off")
    time.sleep(4.3)
    check("and the button calms down", "Click again" not in js("return document.getElementById('chats-view').textContent"))
    js("const b = document.querySelector('#chats-view .soft'); b.click(); b.click()")
    time.sleep(0.8)
    check("messages turn off", hub.config.get("messages") == {"on": False} and "Turn on" in js("return document.getElementById('chats-view').textContent"))
    js("document.getElementById('back').click()")
    time.sleep(0.3)


def check_claude():
    """Write to an idle session, and answer a multiple-choice question."""
    import subprocess as sp
    hook = lambda *a: sp.Popen([str(sandbox.HOOK), "claude", *a], stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE)  # noqa: E731
    demo.hook("claude", "d9", "UserPromptSubmit", "/home/demo/site", prompt="Build the page")
    demo.hook("claude", "d9", "Stop", "/home/demo/site", last_assistant_message="The page is ready.\n\n" + "\n".join(f"- point {i}" for i in range(40)) + "\n\nShall I publish it?")
    p = hook("reply")
    p.stdin.write(json.dumps({"session_id": "d9", "hook_event_name": "Stop", "cwd": "/home/demo/site"}).encode())
    p.stdin.close()
    time.sleep(1)
    js("document.getElementById('pill').click()")
    time.sleep(0.5)
    text = js("return document.getElementById('talk-view').textContent")
    check("clicking Claude shows its message and a reply box", "Shall I publish it?" in text and js("return !document.querySelector('#talk-view .field').hidden"), text)
    check("the answer has the room, without your prompt or the folder", "Build the page" not in text and "/home/demo" not in text
          and js("const b = document.querySelector('#talk-view .bubble').getBoundingClientRect(), f = document.querySelector('#talk-view .field').getBoundingClientRect(), p = document.getElementById('foot').getBoundingClientRect();"
                 "return b.height > 300 && f.height > 50 && f.bottom <= p.top"), text[:80])
    shot("talk-claude")
    js("const b = document.querySelector('#talk-view textarea'); b.value = 'half'; b.dispatchEvent(new Event('input'))")
    t, out = ask("npm publish")
    time.sleep(1)
    check("a request does not interrupt typing", js("return !document.getElementById('talk-view').hidden && document.querySelector('#talk-view textarea').value") == "half"
          and "needs your permission" in js("return document.getElementById('talk-view').innerText"))
    js("const b = document.querySelector('#talk-view textarea'); b.value = 'Yes, publish'; b.dispatchEvent(new Event('input')); document.getElementById('talk-view').requestSubmit()")
    check("the message reaches Claude", p.wait(5) == 2 and p.stderr.read().decode().endswith("Yes, publish"))
    rid = hub.store.snapshot()["requests"][0]["id"]
    hub.decide(rid, "deny", "test")
    t.join(3)
    q = hook()
    q.stdin.write(json.dumps({"session_id": "d9", "hook_event_name": "PermissionRequest", "cwd": "/home/demo/site", "tool_name": "AskUserQuestion", "tool_input": {"questions": [
        {"question": "Where should it go?", "header": "Host", "multiSelect": False,
         "options": [{"label": "Pages", "description": "Free and static"}, {"label": "Server", "description": "Needs a machine"}]}]}}).encode())
    q.stdin.close()
    time.sleep(1.6)
    check("a question shows its options", js("return document.querySelectorAll('.ask .option').length") == 2 and js("return document.querySelector('.ask .allow').disabled"))
    shot("question")
    js("document.querySelectorAll('.ask .option')[1].click()")
    time.sleep(0.2)
    js("document.querySelector('.ask .allow').click()")
    check("the answer reaches Claude", q.wait(5) == 0 and json.loads(q.stdout.read())["hookSpecificOutput"]["decision"]["updatedInput"]["answers"] == {"Where should it go?": "Server"})
    time.sleep(0.8)
    js("document.activeElement?.blur()")


def script():
    for _ in range(40):  # slow machines are still drawing the first animation
        time.sleep(0.25)
        if shapes and shapes[-1][2] < 100:
            break
    time.sleep(0.5)
    check("starts as a small pill", shapes and shapes[-1][3] == 38 and shapes[-1][2] < 100, shapes[-1:])
    check("stuck to the top edge", shapes[-1][1] == 0 and js("return document.documentElement.classList.contains('edge')"), shapes[-1:])
    demo.hook("claude", "d1", "UserPromptSubmit", "/home/demo/api-server", prompt="Run the tests")
    demo.hook("claude", "d1", "PreToolUse", "/home/demo/api-server", tool_name="Bash", tool_input={"command": "npm test"})
    demo.hook("codex", "d2", "UserPromptSubmit", "/home/demo/storefront", prompt="x")
    demo.hook("codex", "d2", "Stop", "/home/demo/storefront", last_assistant_message="Checkout is 3x faster now.")
    time.sleep(1.2)
    check("pill shows the session that just finished", "storefront" in js("return document.getElementById('pill-text').textContent"))
    shot("pill")
    t, out = ask("rm -rf build <img src=x onerror=alert(1)>")
    time.sleep(0.6)
    mode = "return document.getElementById('island').dataset.mode"
    check("a request does not open the island by itself, the pill shows it", js(mode) == "compact"
          and js("return document.getElementById('pill').dataset.state") == "permission", js(mode))
    js("document.getElementById('island').dispatchEvent(new MouseEvent('mouseenter'))")
    time.sleep(0.05)
    check("a cursor passing by does not open it", js(mode) == "compact")
    time.sleep(0.4)
    check("resting the cursor on it opens it, and its buttons ignore clicks at first", js(mode) == "open" and all(d for _, d in js(BUTTONS)), js(BUTTONS))
    js("document.querySelector('.ask .allow').click()")
    time.sleep(1)
    check("early click did nothing", t.is_alive())
    if sandbox.WINDOWS:
        check("opening does not take the keyboard", island._u.GetForegroundWindow() != win.hwnd)
    check("agent text is not markup", js("return document.querySelectorAll('.ask pre *').length") == 0)
    check("clicks outside the island pass through", shapes[-1][2] == 600 and shapes[-1][3] < island.HEIGHT, shapes[-1])
    shot("ask")
    js("document.querySelector('.ask .allow').click()")
    t.join(3)
    check("Allow reaches the agent", b'"allow"' in out.get("reply", b""), out)
    js("document.getElementById('island').dispatchEvent(new MouseEvent('mouseleave'))")  # someone's real cursor may be on it
    time.sleep(1)
    check("closes again", js("return document.getElementById('island').dataset.mode") == "compact")
    t, out = ask("\n".join(f"echo step {i}" for i in range(80)) + "\nrm -rf ~")
    time.sleep(0.6)
    js("document.getElementById('island').dispatchEvent(new MouseEvent('mouseenter'))")
    time.sleep(1.2)
    check("long command must be read before allowing", js(BUTTONS)[2] == ["Scroll to the end to allow", True] and js(BUTTONS)[1] == ["Deny", False], js(BUTTONS))
    shot("long")
    js("const b = document.querySelector('.ask .body'); b.scrollTop = b.scrollHeight")
    time.sleep(0.4)
    check("reading it unlocks Allow", js(BUTTONS)[2] == ["Allow once", False], js(BUTTONS))
    js("document.querySelector('.ask .deny').click()")
    t.join(3)
    check("Deny reaches the agent", b'"deny"' in out.get("reply", b""), out)
    check_claude()
    if sandbox.WINDOWS:
        check_apps()
        check_player()
        check_gemini()
        check_discord()
        check_settings()
        check_hiding()
        check_messages()
    else:
        check_apps_linux()
        check_messages_linux()
        check_settings()
        check_hiding()
    js("document.getElementById('pill').click()")
    time.sleep(0.3)
    js("document.getElementById('phone').click()")
    time.sleep(1)
    check("phone settings list networks", "Turn on" in js("return document.getElementById('phone-view').textContent") or "No private network" in js("return document.getElementById('phone-view').textContent"))
    shot("phone-off")
    # Not on Windows: its firewall would ask about Python.
    if not sandbox.WINDOWS and js("const b = document.querySelector('#phone-view .soft'); b?.click(); return !!b"):
        time.sleep(2.5)
        js("[...document.querySelectorAll('#phone-view button')].find(b => b.textContent === 'Pair a phone')?.click()")
        time.sleep(1)
        check("pairing shows a QR code", js("return !!document.querySelector('#phone-view .qr path')"), js("return document.getElementById('phone-view').textContent"))
        shot("phone-pair")
        js("[...document.querySelectorAll('#phone-view button')].find(b => b.textContent === 'Turn off phone access').click()")
        time.sleep(1.5)
        check("phone access turns off", hub.phone is None)
    js("document.getElementById('back').click(); document.getElementById('weather').click()")
    time.sleep(0.5)
    shot("city")
    js("document.getElementById('back').click()")
    time.sleep(0.4)
    shot("home")


def runner():
    try:
        script()
    except Exception as e:  # report, then close the window either way
        check("no exception", False, repr(e))
    win._later(win._quit)


threading.Thread(target=runner, daemon=True).start()
win.loop() if sandbox.WINDOWS else Gtk.main()
hub.stop()
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(bool(failures))
