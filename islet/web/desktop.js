import { AGENTS, CHATS, STATES, askCard, duration, el, icon, keyed, messageRow, now, renderMedia, renderMeters, sessionRow, sessionTime, syncClock, tick, weatherText } from "./core.js"

const $ = (id) => document.getElementById(id)
const app = window.webkit?.messageHandlers?.islet ?? window.chrome.webview // WebKitGTK on Linux, WebView2 on Windows
const post = (op, data = {}) => app.postMessage(JSON.stringify({ op, ...data }))
document.documentElement.classList.toggle("windows", !window.webkit)
const island = $("island")
let agents = { sessions: [], requests: [] }
let status = {}
let phone = null
let messages = null // stays null where the system has no such thing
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
      if (["finished", "error", "waiting"].includes(s.state) && before.has(s.id) && before.get(s.id) !== s.state) recent = { id: s.id, until: now() + 12 }
    const fresh = data.requests.filter((r) => !seen.has(r.id))
    seen = new Set(data.requests.map((r) => r.id))
    if (fresh.length) {
      view = "home"
      setOpen(true)
    } else if (!data.requests.length && !hovering && view === "home") setOpen(false)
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
  messages(data) {
    messages = data
    if (data.ready) {
      // Those already there when this was turned on are not news.
      const fresh = heard && !data.quiet ? data.items.filter((m) => !heard.has(m.id)) : []
      heard = new Set(data.items.map((m) => m.id))
      if (fresh.length) news = { message: fresh[0], from: now(), until: now() + 8 }
    } else if (!data.on) heard = null
    // Read or dismissed elsewhere: stop showing it.
    if (news && !data.items.some((m) => m.id === news.message.id)) news = null
    if (view === "chats") renderChats()
    render()
  },
  reply(id, value) {
    replies.get(id)?.(value)
    replies.delete(id)
  },
}

// ---------------------------------------------------------------- opening and closing
let hovering = false
let leaveTimer
function setOpen(value) {
  if (open === value) return
  open = value
  if (!open) {
    view = "home"
    post("focus", { on: false })
  }
  post("watch", { on: open })
  render()
}
const openChat = (app) => post("messages.open", { app })
$("pill").addEventListener("click", () => {
  const shown = currentNews()
  // A message that appeared just as you clicked was not what you were aiming at.
  if (!shown || now() - shown.from < 0.5) return setOpen(true)
  news = null
  openChat(shown.message.app)
  render()
})
island.addEventListener("mouseenter", () => {
  hovering = true
  clearTimeout(leaveTimer)
})
document.documentElement.addEventListener("mouseleave", leave)
island.addEventListener("mouseleave", leave)
function leave() {
  hovering = false
  clearTimeout(leaveTimer)
  // Unanswered requests and half-finished forms keep the island open.
  leaveTimer = setTimeout(() => !agents.requests.length && view === "home" && setOpen(false), 650)
}
document.addEventListener("keydown", (e) => e.key === "Escape" && (view === "home" ? setOpen(false) : show("home")))

function show(next) {
  view = next
  post("focus", { on: view === "city" })
  render()
  if (view === "phone") {
    renderPhone()
    post("phone.look")
  }
  if (view === "chats") renderChats()
  if (view === "city") {
    $("city").value = status.weather?.city ?? ""
    $("city-error").textContent = ""
    setTimeout(() => $("city").focus(), 80)
  }
}
$("phone").addEventListener("click", () => show("phone"))
$("chats").addEventListener("click", () => show("chats"))
$("weather").addEventListener("click", () => show("city"))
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
const decide = async (id, decision) => ((await ask("decide", { id, decision })) ? null : "This request was already answered.")

function headline() {
  const live = agents.sessions.filter((s) => !s.ended)
  const pick = (state) => live.find((s) => s.state === state)
  return pick("permission") || (recent && now() < recent.until && live.find((s) => s.id === recent.id)) || pick("waiting") || pick("error") || pick("working") || null
}

// A request from an agent outranks a message.
const currentNews = () => (news && now() < news.until && headline()?.state !== "permission" ? news : null)

function renderPill() {
  const shown = currentNews()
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
      pill.setAttribute("aria-label", `${CHATS[m.app]}, ${m.who}: ${m.text}. Open ${CHATS[m.app]}`)
    }
    return 400
  }
  const s = headline()
  const live = agents.sessions.filter((x) => !x.ended)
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
    $("city-view").hidden = view !== "city"
    $("back").hidden = view === "home"
    $("phone").hidden = $("quit").hidden = view !== "home"
    $("chats").hidden = view !== "home" || !messages
    if (view === "home") {
      keyed($("asks"), agents.requests, (r) => askCard(r, decide))
      keyed($("sessions"), agents.sessions, sessionRow)
      keyed($("messages"), messages?.items ?? [], messageRow(openChat))
      $("empty").hidden = agents.sessions.length > 0
      renderMeters($("meters"), status.system)
      renderMedia($("media"), status.media, (action) => post("media", { action }), (v) => `art?v=${v}`)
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
new ResizeObserver(() => {
  const r = island.getBoundingClientRect()
  const next = [r.left, r.top, r.width, r.height].map(Math.round).join()
  if (next !== shape) {
    shape = next
    post("shape", { rect: next.split(",").map(Number) })
  }
}).observe(island)

// ---------------------------------------------------------------- WhatsApp and Discord settings
function renderChats() {
  const on = messages.on
  $("chats-view").replaceChildren(
    el("h2", { text: "WhatsApp and Discord messages" }),
    el("p", { class: "hint", text: "Islet can show new messages from the WhatsApp and Discord apps on this computer, read from their Windows notifications. Click one to open the app. They are not stored and not sent to your iPhone, but anyone looking at your screen can read them." }),
    el("p", { class: "hint", text: "Nothing pops up in full screen, while presenting or in do not disturb. A chat you muted, or an app whose notifications are off, does not appear." }),
    ...(on && !messages.allowed
      ? [el("p", { class: "warn", text: "Windows is not letting apps read notifications. Allow it under Privacy & security, Notifications." }),
        el("div", {}, el("button", { class: "soft", text: "Open Windows settings", onclick: () => post("messages.settings") }))]
      : []),
    el("div", {}, el("button", { class: "soft", text: on ? "Turn off messages" : "Turn on messages", onclick: () => post("messages.turn", { on: !on }) })),
  )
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
