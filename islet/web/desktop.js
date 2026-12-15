import { AGENTS, CHATS, STATES, askCard, closeButton, duration, el, icon, keyed, messageRow, now, renderMedia, renderMeters, sessionRow, sessionTime, syncClock, tick, weatherText } from "./core.js"

const $ = (id) => document.getElementById(id)
const app = window.webkit?.messageHandlers?.islet ?? window.chrome.webview // WebKitGTK on Linux, WebView2 on Windows
const linux = Boolean(window.webkit?.messageHandlers?.islet)
const post = (op, data = {}) => app.postMessage(JSON.stringify({ op, ...data }))
document.documentElement.classList.toggle("windows", !window.webkit)
const island = $("island")
let agents = { sessions: [], requests: [] }
let status = {}
let phone = null
let messages = null // stays null where the system has no such thing
let gemini = null // the conversation, likewise
let discord = null // servers, channels and the call you are in, likewise
let layout = { edge: true }
let row = [] // apps in the row of icons
let picking = null // {apps, max}: installed apps to choose from, once Windows has listed them
const SHOW = 15 // seconds a notification stays in the pill by itself
let heard = null // ids of messages already announced
let news = null // {message, from, until}: the message the pill shows for a moment
let open = false
let view = "home"
let seen = new Set() // requests that already opened the island once
let recent = null // {id, until}: a session that just finished, shown briefly in the pill

// ---------------------------------------------------------------- answers from the app
const replies = new Map()
let serial = 0
const ask = (op, data) =>
  new Promise((resolve) => {
    replies.set(++serial, resolve)
    post(op, { ...data, reply: serial })
  })

window.islet = {
  agents(data) {
    syncClock(data.now)
    const before = new Map(agents.sessions.map((s) => [s.id, s.state]))
    agents = data
    for (const s of data.sessions)
      // News that came in one go can hold a session's whole first turn.
      if (["finished", "error", "waiting"].includes(s.state) && (before.has(s.id) ? before.get(s.id) !== s.state : s.turnEnded && now() - s.turnEnded < 5)) recent = { id: s.id, until: now() + SHOW }
    // A request no longer opens the island: the pill shows it, and the island opens under the cursor.
    seen = new Set(data.requests.map((r) => r.id))
    if (!hovering && view === "home" && !hasKeyboard) setOpen(false)
    if (view === "talk") updateTalk()
    if (view === "gemini") updateGemini()
    render()
  },
  status(data) {
    status = data
    render()
  },
  phone(data) {
    phone = data
    if (view === "phone") renderPhone()
  },
  // Windows only: icons of the installed apps, without words, plus the way back to the last one used.
  apps(list) {
    row = list
    if (view === "apps" && picking) renderPicker()
    const json = JSON.stringify(list)
    if ($("apps").json === json) return
    $("apps").json = json
    const button = (label, inside, op, data) => el("button", { "aria-label": label, onclick: () => (post(op, data), setOpen(false)) }, inside)
    $("apps").replaceChildren(
      button("Go back to the last app", icon("back", 22), "app.back"),
      ...list.map((app) => {
        const image = el("img", { src: `app-${app.key}`, alt: "", draggable: "false" })
        if (app.kind === "gemini") return el("button", { "aria-label": "Talk to Gemini", onclick: openGemini }, image)
        return button(`Open ${app.name}`, image, "app.open", { key: app.key })
      }),
      el("button", { class: "add", "aria-label": "Choose the apps in this row", onclick: openPicker }, icon("plus", 18)))
    $("apps").hidden = false
  },
  gemini(data) {
    const before = gemini
    gemini = data
    const last = data.turns.at(-1)
    if (before?.busy && !data.busy && last?.from === "gemini" && !(open && view === "gemini") && !messages?.quiet)
      news = { message: { id: `gemini-${data.turns.length}-${now()}`, app: "gemini", who: "Gemini", text: last.text, local: true }, from: now(), until: now() + SHOW }
    if (view === "gemini") updateGemini(before)
    render()
  },
  discord(data) {
    discord = data
    if (view === "discord") renderDiscordSettings()
    render()
  },
  messages(data) {
    messages = data
    if (data.ready) {
      // Those already there when this was turned on are not news.
      const fresh = heard && !data.quiet ? data.items.filter((m) => !heard.has(m.id)) : []
      heard = new Set(data.items.map((m) => m.id))
      if (fresh.length) news = { message: fresh[0], from: now(), until: now() + SHOW }
    } else if (!data.on) heard = null
    // Read or dismissed elsewhere: stop showing it.
    if (news && !news.message.local && !data.items.some((m) => m.id === news.message.id)) news = null
    if (view === "chats") renderChats()
    render()
  },
  // Stuck to the top edge or a little below it, as chosen in Settings.
  layout(data) {
    layout = data
    document.documentElement.classList.toggle("edge", data.edge)
    if (view === "settings" && screens) drawSettings()
  },
  reply(id, value) {
    replies.get(id)?.(value)
    replies.delete(id)
  },
}

// ---------------------------------------------------------------- the keyboard
// Asked for only when it changes: asking again moves the focus inside the page, and a text box that
// asks on focus would then ask forever.
let hasKeyboard = false
function keyboard(on) {
  if (hasKeyboard === on) return
  hasKeyboard = on
  post("focus", { on })
}
// Clicking another window takes it away without asking.
window.addEventListener("blur", () => (hasKeyboard = false))

// ---------------------------------------------------------------- opening and closing
let hovering = false
let leaveTimer
function setOpen(value) {
  if (open === value || (value && gone)) return // away with the shortcut, it opens only once it is back
  open = value
  if (!open) {
    view = "home"
    keyboard(false)
  }
  post("watch", { on: open })
  render()
}
$("pill").addEventListener("click", () => {
  const shown = currentNews()
  // A message that appeared just as you clicked was not what you were aiming at.
  if (shown && now() - shown.from >= 0.5) {
    news = null
    return shown.message.local ? openGemini() : talk({ message: shown.message })
  }
  const s = headline()
  if (!shown && s && !agents.requests.length && (s.canReply || s.message) && ["finished", "waiting", "error"].includes(s.state)) return talk({ session: s })
  setOpen(true)
})
// The island opens under the cursor, after a moment: a cursor on its way to the browser's tabs is not asking for it.
const HOVER_OPEN = 200
let enterTimer
island.addEventListener("mouseenter", () => {
  hovering = true
  clearTimeout(leaveTimer)
  clearTimeout(enterTimer)
  if (!open) enterTimer = setTimeout(() => hovering && !open && setOpen(true), HOVER_OPEN)
})
document.documentElement.addEventListener("mouseleave", leave)
island.addEventListener("mouseleave", leave)
function leave() {
  hovering = false
  clearTimeout(enterTimer)
  clearTimeout(leaveTimer)
  // It closes when the cursor leaves, unless something is being written in it or another view is open.
  leaveTimer = setTimeout(() => !hovering && view === "home" && !hasKeyboard && setOpen(false), 650)
}
document.addEventListener("keydown", (e) => e.key === "Escape" && (view === "home" ? setOpen(false) : show("home")))

function show(next) {
  view = next
  keyboard(["city", "talk", "gemini", "apps", "discord"].includes(view))
  render()
  if (view === "phone") {
    renderPhone()
    post("phone.look")
  }
  if (view === "chats") renderChats()
  if (view === "discord") renderDiscordSettings()
  if (view === "settings") renderSettings()
  if (view === "city") {
    $("city").value = status.weather?.city ?? ""
    $("city-error").textContent = ""
    setTimeout(() => $("city").focus(), 80)
  }
}
$("phone").addEventListener("click", () => show("phone"))
$("chats").addEventListener("click", () => show("chats"))
$("discord-settings").addEventListener("click", () => show("discord"))
$("weather").addEventListener("click", () => show("city"))
$("settings").append(icon("gear", 16))
$("settings").addEventListener("click", () => show(view === "settings" ? "home" : "settings"))
$("back").addEventListener("click", () => show("home"))
$("quit").addEventListener("click", () => post("quit"))
$("city-view").addEventListener("submit", async (e) => {
  e.preventDefault()
  $("city-error").textContent = ""
  const problem = await ask("weather", { city: $("city").value })
  if (problem) $("city-error").textContent = problem
  else show("home")
})

// ---------------------------------------------------------------- rendering
const decide = async (id, decision, answers) => ((await ask("decide", { id, decision, answers })) ? null : "This request was already answered.")
// Text boxes inside a request take the keyboard only when you click them.
$("asks").addEventListener("focusin", (e) => e.target.matches("input") && keyboard(true))

// Sessions you closed with the X, as they were then. One comes back when something new happens in it.
const closed = new Map()
const stamp = (s) => `${s.state} ${s.turnStarted} ${s.turnEnded}`
const isClosed = (s) => s.state !== "permission" && closed.get(s.id) === stamp(s)
const visible = () => agents.sessions.filter((s) => !isClosed(s))
function closeSession(id) {
  const s = agents.sessions.find((x) => x.id === id)
  if (s) closed.set(id, stamp(s))
  if (recent?.id === id) recent = null
}

function headline() {
  const live = visible().filter((s) => !s.ended)
  const pick = (state) => live.find((s) => s.state === state)
  return pick("permission") || (recent && now() < recent.until && live.find((s) => s.id === recent.id)) || pick("waiting") || pick("error") || pick("working") || null
}

// Take a message away, here and from Windows' own list.
function dismiss(message) {
  if (news?.message.id === message.id) news = null
  if (message.local) return
  if (messages) messages = { ...messages, items: messages.items.filter((m) => m.id !== message.id) }
  post("messages.dismiss", { id: message.id })
}

// The agent session the pill shows only because something just happened in it.
const currentRecent = () => {
  const s = headline()
  return s && s.state !== "permission" && recent && now() < recent.until && recent.id === s.id ? s : null
}

$("pill-close").append(icon("close", 11))
$("pill-close").addEventListener("click", () => {
  const shown = currentNews()
  if (shown) dismiss(shown.message)
  else closeSession(recent.id)
  render()
})

// A request from an agent outranks a message.
const currentNews = () => (news && now() < news.until && headline()?.state !== "permission" ? news : null)

function renderPill() {
  const shown = currentNews()
  const closable = !open && Boolean(shown || currentRecent())
  // It does not run away from a cursor that is on it.
  if (closable && hovering) (shown ?? recent).until = Math.max((shown ?? recent).until, now() + 4)
  $("pill-close").hidden = !closable
  $("pill").classList.toggle("closing", closable)
  if (shown) {
    const m = shown.message
    const pill = $("pill")
    if (pill.key !== m.id) {
      pill.key = m.id
      pill.dataset.state = "idle"
      pill.classList.remove("bare")
      $("pill-left").replaceChildren(el("span", { class: m.app }, icon(m.app, 17)))
      $("pill-text").replaceChildren(m.who, el("span", { class: "sub", text: `  ${m.text}` }))
      $("pill-right").textContent = ""
      pill.setAttribute("aria-label", `${CHATS[m.app]}, ${m.who}: ${m.text}. Read it and reply`)
    }
    return 400
  }
  const s = headline()
  const live = visible().filter((x) => !x.ended)
  const others = live.filter((x) => x !== s).slice(0, 4)
  const pill = $("pill")
  const time = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
  const key = JSON.stringify([s?.id, s?.state, s?.project, s?.activity, others.map((o) => o.state), s ? null : weatherText(status.weather)])
  if (pill.key !== key) {
    pill.key = key
    pill.dataset.state = s?.state ?? "idle"
    pill.classList.toggle("bare", !s && !others.length && !weatherText(status.weather))
    $("pill-left").replaceChildren(...(s ? [el("span", { class: `lead ${s.agent}` }, icon(s.agent, 17))] : []), ...others.map((o) => el("span", { class: "dot", "data-state": o.state, title: `${o.project}: ${STATES[o.state]}` })))
    const w = weatherText(status.weather)
    $("pill-text").replaceChildren(...(s
      ? [s.project, el("span", { class: "sub", text: `  ${s.state === "working" ? s.activity || "Working" : STATES[s.state]}` })]
      : [w || ""]))
    pill.setAttribute("aria-label", s ? `${AGENTS[s.agent]}, ${s.project}: ${STATES[s.state]}. Open Islet` : "Open Islet")
  }
  $("pill-right").textContent = !s ? time : s.turnStarted ? duration((s.turnEnded ?? now()) - s.turnStarted) : ""
  return s ? 400 : others.length || weatherText(status.weather) ? 210 : 76
}

function render() {
  const width = renderPill()
  const panel = $("panel")
  panel.hidden = !open
  $("pill").setAttribute("aria-expanded", String(open))
  $("pill").tabIndex = open ? -1 : 0
  if (open) {
    const d = new Date()
    $("clock").textContent = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    $("date").textContent = d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" })
    const w = status.weather
    $("weather").textContent = !w ? "Set up weather" : w.temp === null ? weatherText(w) : `${w.city} ${weatherText(w)}, ${w.high}° / ${w.low}°`
    $("home").hidden = view !== "home"
    $("phone-view").hidden = view !== "phone"
    $("chats-view").hidden = view !== "chats"
    $("apps-view").hidden = view !== "apps"
    $("discord-view").hidden = view !== "discord"
    $("settings-view").hidden = view !== "settings"
    $("settings").classList.toggle("on", view === "settings")
    $("talk-view").hidden = view !== "talk"
    $("gemini-view").hidden = view !== "gemini"
    $("city-view").hidden = view !== "city"
    $("back").hidden = view === "home"
    $("phone").hidden = $("quit").hidden = view !== "home"
    $("chats").hidden = view !== "home" || !messages
    $("discord-settings").hidden = view !== "home" || !discord
    if (view === "home") {
      keyed($("asks"), agents.requests, (r) => askCard(r, decide))
      const sessions = visible()
      keyed($("sessions"), sessions, (s) => el("div", { class: "closable" }, sessionRow(s, null, (session) => talk({ session })),
        closeButton(`Close ${s.project}`, () => (closeSession(s.id), render()))))
      keyed($("messages"), messages?.items ?? [], messageRow((message) => talk({ message }), (message) => (dismiss(message), render())))
      $("empty").hidden = sessions.length > 0 || Boolean(messages?.items.length)
      renderDiscord()
      renderMeters($("meters"), status.system)
      renderMedia($("media"), status.media, (action) => post("media", { action }), (v) => `art?v=${v}`, async () => {
        setOpen(false)
        await ask("media.open")
      })
    }
  }
  island.dataset.mode = open ? "open" : "compact"
  fit(width)
}

let compactWidth = 150
function fit(width = compactWidth) {
  compactWidth = width
  const h = open ? Math.min($("panel").offsetHeight, 640) : 38
  island.style.width = `${open ? 600 : width}px`
  island.style.height = `${h}px`
}
new ResizeObserver(() => fit()).observe($("panel"))

// Clicks outside the island must reach the windows below, so tell the app its shape.
let shape = ""
let gone = false // slid up out of the screen with the shortcut: nothing there takes clicks
function sendShape() {
  // Where the island rests, not where an animation has it now: on its way back it is still above the screen,
  // and a region measured then would hide it once it arrives.
  const box = [island.offsetLeft, island.offsetTop, island.offsetWidth, island.offsetHeight]
  const next = (gone ? [0, 0, 0, 0] : box).map(Math.round).join()
  if (next !== shape) {
    shape = next
    post("shape", { rect: next.split(",").map(Number) })
  }
}
new ResizeObserver(() => !gone && sendShape()).observe(island)

let goneTimer
window.islet.gone = (on) => {
  gone = on
  clearTimeout(goneTimer)
  if (on) {
    clearTimeout(enterTimer)
    setOpen(false)
    island.classList.add("gone")
    goneTimer = setTimeout(() => gone && sendShape(), 260) // once it has slid away
  } else {
    sendShape() // the region first, so the way down is seen
    island.classList.remove("gone")
  }
}

// ---------------------------------------------------------------- one message or session, and your reply
let talking = null // {key, message | session id, parts}
const drafts = new Map()
const drafting = () => Boolean((view === "talk" && talking?.box?.value.trim()) || (view === "gemini" && (gemini?.busy || talkingTo?.box.value.trim())))

function talk({ message, session }) {
  const key = message ? `m:${message.id}` : `s:${session.id}`
  const windows = !window.webkit
  const opens = windows || Boolean(message) // on Linux, only a message's app can be brought forward from here
  const name = message ? CHATS[message.app] : AGENTS[session.agent]
  const status = el("p", { class: "warn", role: "status" })
  const hint = el("p", { class: "hint" })
  const waiting = el("button", { class: "soft", type: "button", text: "An agent needs your permission. Show it", hidden: true, onclick: () => show("home") })
  const box = el("textarea", { "aria-label": `Reply to ${message ? message.who : name}`, placeholder: "Write a reply", maxlength: message ? "4000" : "20000" })
  box.value = drafts.get(key) ?? ""
  const send = el("button", { class: "solid", text: "Send" })
  const field = el("div", { class: "field" }, box, send)
  // Reading it here is the first click; clicking the message itself opens the app.
  const openApp = async () => {
    if (String(getSelection())) return // selecting text is not asking for the app
    if (message) post("messages.open", { id: message.id })
    else {
      const problem = await ask("session.open", { id: session.id })
      if (problem) return (status.textContent = problem)
    }
    setOpen(false)
  }
  const bubble = el(opens ? "button" : "div", { class: "bubble", type: opens && "button", title: opens && `Open ${name}`, onclick: opens && openApp })
  talking = { key, message, session: session?.id, name, windows, status, hint, waiting, box, send, field, bubble, busy: false }
  const agent = message ? message.app : session.agent
  $("talk-view").replaceChildren(
    el("div", { class: "talk-top" }, el("span", { class: agent }, icon(agent, 18)), el("div", {}, el("h2", { text: message ? message.who : session.project }), el("div", { class: "from", text: name })),
      el("div", { class: "actions" }, opens && el("button", { class: "soft", type: "button", text: `Open ${name}`, onclick: openApp }),
        closeButton(`Close this ${message ? "message" : "session"}`, () => {
          drafts.delete(key)
          if (message) dismiss(message)
          else closeSession(session.id)
          setOpen(false)
        }))),
    bubble, field, hint, status, waiting)
  box.addEventListener("input", () => {
    drafts.set(key, box.value)
    updateTalk()
  })
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey || e.isComposing) return
    e.preventDefault()
    if (!send.disabled) $("talk-view").requestSubmit()
  })
  show("talk")
  setOpen(true)
  updateTalk()
  setTimeout(() => talking?.box === box && !field.hidden && box.focus(), 80)
}

function updateTalk() {
  const t = talking
  t.waiting.hidden = !agents.requests.length
  let can = t.message?.canReply
  if (t.message) {
    if (t.bubble.textContent !== t.message.text) t.bubble.textContent = t.message.text || "(no text)"
    t.send.textContent = can ? "Send" : `Copy and open ${t.name}`
    t.hint.textContent = can
      ? `Enter sends it through ${t.name}. Shift+Enter starts a new line.`
      : `${t.name} does not let other programs reply. Islet copies your text and opens ${t.name}; go to the conversation and paste it with Ctrl+V.`
    can = true
  } else {
    const s = agents.sessions.find((x) => x.id === t.session)
    const text = s?.message || (s ? s.activity || "No message yet." : "This session was closed.")
    if (t.bubble.textContent !== text) t.bubble.textContent = text
    can = Boolean(s?.canReply)
    t.hint.textContent = can
      ? "Enter sends it to this session. Shift+Enter starts a new line."
      : !s || s.ended ? ""
      : s.agent !== "claude" ? `Islet cannot write to ${t.name}. Reply in its own window.`
      : s.state === "working" ? "Claude is working. You can reply here when it finishes."
      : "This session is not listening to Islet yet. It will after its next reply, or restart it."
  }
  t.field.hidden = !can && !t.box.value
  t.send.disabled = t.busy || !can || !t.box.value.trim()
}

$("talk-view").addEventListener("submit", async (e) => {
  e.preventDefault()
  const t = talking
  const text = t.box.value.trim()
  if (!text || t.busy) return
  if (t.message && !t.message.canReply) {
    post("copy", { text })
    post("messages.open", { id: t.message.id })
    drafts.delete(t.key)
    return setOpen(false)
  }
  t.busy = true
  t.status.textContent = ""
  updateTalk()
  const problem = await (t.message ? ask("messages.reply", { id: t.message.id, text }) : ask("session.reply", { id: t.session, text }))
  t.busy = false
  if (problem) t.status.textContent = problem
  else {
    drafts.delete(t.key)
    t.box.value = ""
    if (talking === t && view === "talk") setOpen(false)
  }
  if (talking === t && view === "talk") updateTalk()
})

// Going to another window puts Gemini away, unless something is half written. An open message stays.
window.addEventListener("blur", () => setTimeout(() => view === "gemini" && gemini?.key && !document.hasFocus() && !hovering && !drafting() && setOpen(false), 150))

// ---------------------------------------------------------------- choosing the apps in the row
let search = ""

async function openPicker() {
  picking = null
  show("apps")
  setOpen(true)
  renderPicker()
  const found = await ask("apps.list")
  picking = found
  if (view === "apps") renderPicker()
}

function choose(keys, names = {}) {
  post("apps.set", { keys, names })
}

function renderPicker() {
  const box = $("apps-view")
  const input = box.querySelector("input") ?? el("input", { type: "search", placeholder: "Search your apps", "aria-label": "Search your apps", autocomplete: "off", spellcheck: "false" })
  if (!input.wired) {
    input.wired = true
    input.addEventListener("input", () => ((search = input.value), renderPicker()))
  }
  const keys = row.map((a) => a.key)
  const full = picking && keys.length >= picking.max
  const item = (app, chosen) =>
    el("div", { class: "pick" }, el("img", { src: `app-${app.key}`, alt: "", loading: "lazy", draggable: "false" }), el("span", { text: app.name }),
      chosen
        ? el("button", { class: "soft", text: "Remove", onclick: () => choose(keys.filter((k) => k !== app.key)) })
        : el("button", { class: "soft", text: "Add", disabled: full, title: full ? `At most ${picking.max} apps fit in the row` : undefined,
            onclick: () => choose([...keys, app.key], { [app.key]: app.name }) }))
  const words = search.trim().toLowerCase()
  const others = picking ? picking.apps.filter((a) => !keys.includes(a.key) && (!words || a.name.toLowerCase().includes(words))) : []
  const parts = [
    el("h2", { text: "Apps in the row" }),
    el("p", { class: "hint", text: "The arrow that goes back to your last app is always there. Gemini opens a conversation here; other apps open themselves." }),
    el("div", { class: "picks" }, ...row.map((a) => item(a, true))),
    el("h2", { text: "Add an app" }),
    input,
    picking ? el("div", { class: "picks others" }, ...others.slice(0, 60).map((a) => item(a, false)),
      ...(others.length > 60 ? [el("p", { class: "hint", text: `${others.length - 60} more. Search to find them.` })] : []),
      ...(!others.length ? [el("p", { class: "hint", text: words ? "No app with that name." : "Every app is already in the row." })] : []))
      : el("p", { class: "hint", text: "Looking for your apps…" }),
  ]
  const scroll = box.querySelector(".others")?.scrollTop ?? 0
  const had = document.activeElement === input
  box.replaceChildren(...parts)
  if (box.querySelector(".others")) box.querySelector(".others").scrollTop = scroll
  if (had) input.focus()
}

// ---------------------------------------------------------------- Gemini
let talkingTo = null // the parts of the page that change while it is open
let unsent = ""

function openGemini() {
  if (!gemini) return
  show("gemini")
  setOpen(true)
  renderGemini()
}

function renderGemini() {
  const waiting = el("button", { class: "soft", type: "button", text: "An agent needs your permission. Show it", hidden: true, onclick: () => show("home") })
  const status = el("p", { class: "warn", role: "status" })
  const box = gemini.key
    ? el("textarea", { "aria-label": "Message to Gemini", placeholder: "Ask Gemini", maxlength: "20000" })
    : el("input", { type: "password", "aria-label": "Gemini API key", placeholder: "Paste your key here", autocomplete: "off", spellcheck: "false", maxlength: "300" })
  const send = el("button", { class: "solid", text: gemini.key ? "Send" : "Save key" })
  const turns = el("div", { class: "turns", "aria-live": "polite" })
  const actions = [
    gemini.key && el("button", { class: "soft", type: "button", text: "New chat", onclick: () => post("gemini.new") }),
    el("button", { class: "soft", type: "button", text: "Open Gemini", onclick: () => (post("app.open", { name: "gemini" }), setOpen(false)) }),
  ].filter(Boolean)
  const top = el("div", { class: "talk-top" }, el("span", { class: "gemini" }, icon("gemini", 18)),
    el("div", {}, el("h2", { text: "Gemini" }), el("div", { class: "from", text: "Separate from the conversations in the Gemini app" })), el("div", { class: "actions" }, ...actions))
  talkingTo = { key: gemini.key, waiting, status, box, send, turns, saving: false }
  if (gemini.key) {
    box.value = unsent
    $("gemini-view").replaceChildren(top, turns, el("div", { class: "field" }, box, send), status, waiting,
      el("p", { class: "hint" }, "Google receives what you write here. ", el("button", { type: "button", class: "link", text: "Remove my key", onclick: () => post("gemini.forget") })))
  } else {
    $("gemini-view").replaceChildren(top,
      el("p", { class: "hint", text: "To talk to Gemini here, Islet needs an API key of yours. Creating one at Google AI Studio is free, and you must be 18 or older. The key stays encrypted on this computer." }),
      el("p", { class: "warn", text: "On Google's free plan, what you write and the answers may be used to improve its products, and people may read them. Do not send anything private." }),
      el("div", {}, el("button", { class: "soft", type: "button", text: "Create a key in the browser", onclick: () => post("gemini.page") })),
      el("div", { class: "field" }, box, send), status, waiting)
  }
  box.addEventListener("input", () => {
    if (gemini.key) unsent = box.value
    updateGemini()
  })
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey || e.isComposing) return
    e.preventDefault()
    if (!send.disabled) $("gemini-view").requestSubmit()
  })
  updateGemini()
  setTimeout(() => talkingTo?.box === box && box.focus(), 80)
}

function updateGemini(before) {
  const t = talkingTo
  if (!t || t.key !== gemini.key) return renderGemini() // a key was saved or removed
  t.waiting.hidden = !agents.requests.length
  const shown = JSON.stringify([gemini.turns, gemini.busy])
  if (t.shown !== shown) {
    t.shown = shown
    t.turns.replaceChildren(...gemini.turns.map((turn) => el("div", { class: turn.from === "you" ? "you" : "", text: turn.text })), ...(gemini.busy ? [el("div", { class: "busy", text: "Thinking…" })] : []))
    t.turns.scrollTop = t.turns.scrollHeight
  }
  if (before) {
    t.status.textContent = gemini.error ?? ""
    // It did not go through: put the text back, unless something new is being written.
    if (before.busy && gemini.error && !t.box.value) t.box.value = unsent = before.turns.at(-1)?.text ?? ""
  }
  t.send.disabled = gemini.busy || t.saving || !t.box.value.trim()
}

$("gemini-view").addEventListener("submit", async (e) => {
  e.preventDefault()
  const t = talkingTo
  const text = t.box.value.trim()
  if (!text || gemini.busy || t.saving) return
  t.status.textContent = ""
  if (t.key) {
    post("gemini.ask", { text })
    t.box.value = unsent = ""
    return updateGemini()
  }
  t.saving = true
  updateGemini()
  const problem = await ask("gemini.key", { key: text })
  t.saving = false
  if (problem) {
    t.status.textContent = problem
    updateGemini()
  }
})

// ---------------------------------------------------------------- WhatsApp and Discord settings
function renderChats() {
  const on = messages.on
  $("chats-view").replaceChildren(
    el("h2", { text: "Messages from your apps" }),
    el("p", { class: "hint", text: linux
      ? "Islet can show new messages from WhatsApp in Ferdium and from Discord, read from their desktop notifications. Click one to read it, and click again to open the app and answer there. They stay on the island until you close or open them, only in memory, and never go to your iPhone. Anyone looking at your screen can read them."
      : "Islet can show new messages from the WhatsApp, Discord and Gemini apps on this computer, read from their Windows notifications. Click one to read and answer it, and click again to open the app. They stay on the island until you close, open or answer them, only in memory, and never go to your iPhone. Anyone looking at your screen can read them." }),
    el("p", { class: "hint", text: linux
      ? "Nothing pops up while notifications are off in Cinnamon. A chat you muted, or an app whose notifications are off, does not appear."
      : "Nothing pops up in full screen, while presenting or in do not disturb. A chat you muted, or an app whose notifications are off, does not appear." }),
    ...(on && !messages.allowed
      ? linux
        ? [el("p", { class: "warn", text: "The session bus did not let Islet read notifications." })]
        : [el("p", { class: "warn", text: "Windows is not letting apps read notifications. Allow it under Privacy & security, Notifications." }),
          el("div", {}, el("button", { class: "soft", text: "Open Windows settings", onclick: () => post("messages.settings") }))]
      : []),
    el("div", {}, on ? turnOff() : el("button", { class: "soft", text: "Turn on messages", onclick: () => post("messages.turn", { on: true }) })),
  )
}

// Turning messages off takes a second click, so it never happens by accident.
function turnOff() {
  let timer
  const button = el("button", { class: "soft", text: "Turn off messages" })
  button.addEventListener("click", () => {
    if (button.dataset.armed) return post("messages.turn", { on: false })
    button.dataset.armed = "1"
    button.classList.add("danger")
    button.textContent = "Click again to turn off"
    clearTimeout(timer)
    timer = setTimeout(() => {
      delete button.dataset.armed
      button.classList.remove("danger")
      button.textContent = "Turn off messages"
    }, 4000)
  })
  return button
}

// ---------------------------------------------------------------- Discord: servers, channels and the call you are in
const DISCORD_WAIT = {
  connecting: "Connecting to Discord…",
  authorizing: "Discord is asking whether to allow Islet. Answer in the Discord window.",
  closed: "Open the Discord app to see your servers here.",
}

function initials(name) {
  const words = name.replace(/[^\p{L}\p{N} ]/gu, " ").trim().split(/\s+/).filter(Boolean)
  return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? "?").slice(0, 2)).toUpperCase()
}

// Each part is redrawn only when its own data changes, so a list being scrolled is never rebuilt under the
// cursor, and someone starting to speak touches nothing but the names.
function part(slot, data, build) {
  const json = JSON.stringify(data)
  if (slot.json === json) return
  slot.json = json
  const children = data === null ? [] : build()
  slot.replaceChildren(...children)
  slot.hidden = !children.length
}

const mutedMark = (p) => (p.deafened ? icon("headset-off", 12) : p.muted ? icon("mic-off", 12) : null)

function renderDiscord() {
  const box = $("discord")
  const d = discord
  box.hidden = !d?.on
  if (box.hidden) return
  if (!box.slots) {
    box.slots = { note: el("div", { class: "discord-note" }), call: el("div", { class: "call" }), guilds: el("div", { class: "guilds", role: "list" }),
      channels: el("div", { class: "channels" }), error: el("p", { class: "warn" }) }
    box.replaceChildren(...Object.values(box.slots))
  }
  const { note, call, guilds, channels, error } = box.slots
  const ready = d.status === "ready"
  part(note, ready ? null : [d.status, d.error], () => {
    const text = d.status === "setup" ? "Discord needs your application's ID and secret." : d.error || DISCORD_WAIT[d.status] || "Discord is off."
    return [el("span", { class: "discord" }, icon("discord", 16)), el("span", { text }),
      d.status === "setup" || d.error ? el("button", { class: "soft", type: "button", text: d.status === "setup" ? "Set up" : "Settings", onclick: () => show("discord") }) : null].filter(Boolean)
  })
  const c = ready ? d.call : null
  part(call, c && [c, d.mute, d.deaf], () => {
    const control = (label, name, on, what) =>
      el("button", { class: `round${on ? " on" : ""}`, type: "button", "aria-label": label, "aria-pressed": String(on), title: label, onclick: () => post("discord.toggle", { what }) }, icon(name, 18))
    return [
      el("div", { class: "call-top" }, el("span", { class: "discord" }, icon("speaker", 16)),
        el("div", { class: "call-name" }, el("strong", { text: c.name }), c.guild ? el("span", { class: "sub", text: c.guild }) : null),
        el("div", { class: "call-controls" },
          control(d.mute ? "Turn on your microphone" : "Mute your microphone", d.mute ? "mic-off" : "mic", d.mute, "mute"),
          control(d.deaf ? "Turn your sound back on" : "Turn off your sound", d.deaf ? "headset-off" : "headset", d.deaf, "deaf"),
          el("button", { class: "round leave", type: "button", "aria-label": "Leave the call", title: "Leave the call", onclick: () => post("discord.leave") }, icon("hangup", 18)))),
      el("div", { class: "people" }, ...c.people.map((p) =>
        el("span", { class: `who${p.speaking ? " speaking" : ""}`, title: p.muted ? `${p.name} (muted)` : p.name }, p.name, mutedMark(p)))),
    ]
  })
  part(guilds, ready ? [d.guilds, d.guild] : null, () => d.guilds.length
    ? d.guilds.map((g) => el("button", { class: `guild${d.guild === g.id ? " open" : ""}`, type: "button", role: "listitem", title: g.name, "aria-label": g.name,
        "aria-expanded": String(d.guild === g.id), onclick: () => post("discord.guild", { id: g.id }) }, initials(g.name)))
    : [el("p", { class: "hint", text: "Discord lists no servers for this account." })])
  part(channels, ready && d.guild ? [d.guild, d.channels, c?.id] : null, () => {
    channels.setAttribute("aria-label", `Channels of ${d.guilds.find((g) => g.id === d.guild)?.name ?? ""}`)
    if (!d.channels.length) return [el("p", { class: "hint", text: "No channels you can see here." })]
    return d.channels.map((ch) => {
      const voice = ch.kind === "voice"
      const here = c?.id === ch.id
      const button = el("button", { class: `channel${here ? " here" : ""}`, type: "button", disabled: here,
        title: voice ? (here ? "You are in this call" : `Join ${ch.name}`) : `Open #${ch.name} in Discord`,
        onclick: () => voice ? post("discord.join", { id: ch.id }) : (post("discord.open", { id: ch.id }), setOpen(false)) },
        icon(voice ? "speaker" : "hash", 14), el("span", { text: ch.name }))
      if (!voice || !ch.people?.length) return button
      return el("div", { class: "voice" }, button, el("div", { class: "room" }, ...ch.people.map((p) =>
        el("div", { class: `member${p.speaking ? " speaking" : ""}` }, el("span", { class: "face", text: initials(p.name) }), el("span", { class: "name", text: p.name }), mutedMark(p)))))
    })
  })
  part(error, ready && d.error ? d.error : null, () => [d.error])
}

function renderDiscordSettings() {
  const d = discord
  const box = $("discord-view")
  const parts = [el("h2", { text: "Discord on the island" }),
    el("p", { class: "hint", text: "Islet can show your Discord servers and channels, join a voice channel, and show the call you are in with buttons for your microphone, your sound and leaving. It talks to the Discord app on this computer, never to your account directly." })]
  if (!d.setup) {
    const id = el("input", { "aria-label": "Application ID", placeholder: "Application ID", autocomplete: "off", spellcheck: "false", maxlength: "22", inputmode: "numeric" })
    const secret = el("input", { type: "password", "aria-label": "Client Secret", placeholder: "Client Secret", autocomplete: "off", spellcheck: "false", maxlength: "100" })
    const save = el("button", { class: "solid", text: "Save and connect" })
    const problem = el("p", { class: "warn", role: "alert" })
    parts.push(
      el("ol", { class: "steps" }, ...[
        "Create an application of your own in the Discord Developer Portal. It is free.",
        "On its OAuth2 page, copy the Client ID and reset and copy the Client Secret.",
        "Under Redirects on that page, add http://127.0.0.1 and save.",
        "Paste both here. The secret stays encrypted on this computer. Discord then asks you, once, to allow Islet.",
      ].map((text) => el("li", { text }))),
      el("div", {}, el("button", { class: "soft", type: "button", text: "Open the Developer Portal", onclick: () => post("discord.portal") })),
      el("div", { class: "field" }, id), el("div", { class: "field" }, secret, save), problem)
    box.onsubmit = async (e) => {
      e.preventDefault()
      problem.textContent = ""
      save.disabled = true
      const said = await ask("discord.setup", { id: id.value, secret: secret.value })
      save.disabled = false
      if (said) problem.textContent = said
      else {
        secret.value = ""
        show("home")
      }
    }
    box.replaceChildren(...parts)
    return setTimeout(() => view === "discord" && !id.value && id.focus(), 80)
  }
  box.onsubmit = (e) => e.preventDefault()
  parts.push(el("p", { class: "hint", text: "Server, channel and people's names stay in memory, never go to your iPhone, and anyone looking at your screen can read them. The only request to the internet is the permission exchange with discord.com." }))
  if (d.error) parts.push(el("p", { class: "warn", text: d.error }), el("div", {}, el("button", { class: "soft", type: "button", text: "Try again", onclick: () => post("discord.retry") })))
  parts.push(el("div", { class: "row" }, d.on
    ? el("button", { class: "soft", type: "button", text: "Hide Discord from the island", onclick: () => post("discord.turn", { on: false }) })
    : el("button", { class: "soft", type: "button", text: "Show Discord on the island", onclick: () => post("discord.turn", { on: true }) }),
  el("button", { class: "link", type: "button", text: "Remove the application's secret", onclick: () => post("discord.forget") })))
  box.replaceChildren(...parts)
}

// ---------------------------------------------------------------- settings: which screen the island sits on
let screens = null

async function renderSettings() {
  const box = $("settings-view")
  if (!screens) box.replaceChildren(el("h2", { text: "Settings" }), el("p", { class: "hint", text: "Looking for your screens…" }))
  screens = await ask("screens")
  if (view === "settings") drawSettings()
}

function drawSettings() {
  const box = $("settings-view")
  // The screens as they stand on the desk, scaled down, like Windows' own display settings.
  const left = Math.min(...screens.map((s) => s.rect[0])), top = Math.min(...screens.map((s) => s.rect[1]))
  const wide = Math.max(...screens.map((s) => s.rect[0] + s.rect[2])) - left, high = Math.max(...screens.map((s) => s.rect[1] + s.rect[3])) - top
  const scale = Math.min(500 / wide, 150 / high)
  const px = (n) => `${Math.round(n)}px`
  // Sizes go through the style object: the page's rules forbid style attributes.
  const sized = (node, box) => (Object.assign(node.style, box), node)
  const map = sized(el("div", { class: "screens" }, ...screens.map((s) => sized(
    el("button", { class: `screen${s.here ? " here" : ""}`, type: "button", "aria-pressed": String(s.here), "aria-label": `${s.name}${s.primary ? ", main" : ""}, ${s.rect[2]} by ${s.rect[3]}`,
      onclick: async () => {
        if (s.here) return
        screens = await ask("screen.set", { id: s.id })
        if (view === "settings") drawSettings()
      } },
    el("span", { class: "pin" }), el("strong", { text: s.name }), el("span", { text: `${s.rect[2]} × ${s.rect[3]}${s.primary ? " · main" : ""}` })),
    { left: px((s.rect[0] - left) * scale), top: px((s.rect[1] - top) * scale), width: px(s.rect[2] * scale - 6), height: px(s.rect[3] * scale - 6) }))),
  { width: px(wide * scale), height: px(high * scale) })
  const shortcut = !layout.shortcuts ? null : layout.hotkey
    ? el("p", { class: "hint" }, "Press ", el("kbd", { text: layout.hotkey }), " anywhere to slide the island up out of the screen, and again to bring it back.")
    : el("p", { class: "warn", text: "Ctrl+Alt+I is taken by another program, so the shortcut that hides the island is off. Close that program and restart Islet." })
  const edge = el("button", { class: "switch", type: "button", role: "switch", "aria-checked": String(layout.edge), "aria-label": "Stick to the top edge",
    onclick: () => post("edge.set", { on: !layout.edge }) })
  box.replaceChildren(
    el("h2", { text: "Settings" }),
    el("div", { class: "toggle" }, el("div", {}, el("h3", { text: "Stick to the top edge" }),
      el("p", { class: "hint", text: "The closed island touches the top of the screen, and opens when the cursor rests on it. Off, it sits a little lower, clear of the browser's tabs." })), edge),
    ...(shortcut ? [el("h3", { text: "Hide the island" }), shortcut] : []),
    el("h3", { text: "Screen" }),
    el("p", { class: "hint", text: screens.length > 1
      ? "Click a screen to move the island there. Islet remembers it, and goes back to the main screen while that one is not connected."
      : "The island is on your only screen. Connect another and it appears here." }),
    map)
}

// ---------------------------------------------------------------- iPhone settings
function qr(rows) {
  const ns = "http://www.w3.org/2000/svg"
  const svg = document.createElementNS(ns, "svg")
  svg.setAttribute("viewBox", `0 0 ${rows.length} ${rows.length}`)
  svg.setAttribute("shape-rendering", "crispEdges")
  const path = document.createElementNS(ns, "path")
  path.setAttribute("d", rows.flatMap((row, y) => [...row].map((c, x) => (c === "1" ? `M${x} ${y}h1v1h-1z` : ""))).join(""))
  svg.append(path)
  return svg
}

function renderPhone() {
  const box = $("phone-view")
  if (!phone) return box.replaceChildren(el("p", { class: "hint", text: "Checking your networks…" }))
  const p = phone
  const parts = [el("h2", { text: "Use Islet from your iPhone" })]
  if (p.mode === "off") {
    parts.push(el("p", { class: "hint", text: "Phone access is off. Choose a private network and Islet will listen on that address only. A paired phone can approve commands on this computer, so pair only your own." }))
    for (const c of p.networks)
      parts.push(el("div", { class: "row" },
        el("div", {}, el("div", { text: c.mode === "tunnel" ? `Private tunnel (${c.iface})` : `Local network (${c.iface})` }),
          el("div", { class: "hint", text: c.mode === "tunnel" ? `${c.ip}. Encrypted by the tunnel, and works wherever it connects.` : `${c.ip}. HTTPS with this computer’s own certificate. Works only on this network.` })),
        el("button", { class: "soft", text: "Turn on", onclick: () => post("phone.on", { mode: c.mode, iface: c.iface }) })))
    if (!p.networks.length) parts.push(el("p", { class: "warn", text: "No private network found. Connect to Wi-Fi or set up WireGuard, then come back." }))
  } else {
    if (p.reason) parts.push(el("p", { class: "warn", text: p.reason }))
    if (p.url && p.code)
      parts.push(el("div", { class: "pair" }, el("div", { class: "qr" }, qr(p.qr)),
        el("ol", {}, ...[
          "Scan this with the iPhone camera and open it in Safari.",
          p.secure && "Safari warns that the connection is not private, because the certificate is this computer’s own. Choose Show Details, then visit this website.",
          "For a full-screen app, tap Share, then Add to Home Screen, and open it from there.",
          "Enter this code. It works once, for five minutes.",
        ].filter(Boolean).map((text) => el("li", { text })), el("div", { class: "code", text: `${p.code.slice(0, 4)}-${p.code.slice(4)}` }))))
    else if (p.url) parts.push(el("button", { class: "soft", text: "Pair a phone", onclick: () => post("phone.code") }))
    if (p.firewall) parts.push(el("div", {}, el("p", { class: "hint", text: p.firewallHint }), el("code", { text: p.firewall })))
    if (p.url) parts.push(el("p", { class: "hint", text: `Address: ${p.url}${p.ipUrl !== p.url ? ` or ${p.ipUrl}` : ""}` }))
    if (p.fingerprint && p.code) parts.push(el("p", { class: "hint", text: `Certificate SHA-256: ${p.fingerprint}` }))
  }
  for (const d of p.devices)
    parts.push(el("div", { class: "row" }, el("div", { text: `${d.name}, paired ${new Date(d.paired * 1000).toLocaleDateString()}` }), el("button", { class: "soft", text: "Remove", onclick: () => post("phone.revoke", { id: d.id }) })))
  if (p.mode !== "off") parts.push(el("div", {}, el("button", { class: "soft", text: "Turn off phone access", onclick: () => post("phone.off") })))
  box.replaceChildren(...parts)
}

setInterval(() => {
  tick()
  render()
}, 1000)
render()
post("ready")
