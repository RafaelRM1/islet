// Rendering shared by the island and the phone. Agent text only ever goes in as
// textContent, so nothing an agent writes can become markup.
export const AGENTS = { claude: "Claude Code", codex: "Codex", opencode: "OpenCode" }
export const CHATS = { whatsapp: "WhatsApp", discord: "Discord", gemini: "Gemini" }
export const STATES = { working: "Working", waiting: "Waiting for you", permission: "Needs permission", finished: "Finished", error: "Error", idle: "Ready" }

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag)
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v)
    else if (k === "text") node.textContent = v
    else node.setAttribute(k, v === true ? "" : v)
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false))
  return node
}

const SHAPES = {
  // Simple marks drawn for Islet, not the vendors' logos.
  claude: "M8 1.5v13M1.5 8h13M3.4 3.4l9.2 9.2M12.6 3.4l-9.2 9.2",
  codex: "M2.5 4l4 4-4 4M8.5 12.5h5",
  opencode: "M6 2H2.5v12H6M10 2h3.5v12H10",
  play: "M5 3l8 5-8 5z", pause: "M5 3v10M11 3v10", next: "M3 3l7 5-7 5zM12.5 3v10", previous: "M13 3L6 8l7 5zM3.5 3v10",
  note: "M6 12.5V3l7-1.5V11M6 12.5a2 2 0 11-4 0 2 2 0 014 0zM13 11a2 2 0 11-4 0 2 2 0 014 0z",
  whatsapp: "M2 14l.9-3.2A6 6 0 115.3 13.200zM6 6.200c.2 2 1.800 3.600 3.800 3.800",
  discord: "M2.500 9.500V8a5.500 5.500 0 0111 0v1.500M2.500 9h2v4h-2zM11.500 9h2v4h-2z",
  gemini: "M8 1.500c.4 3.700 2.800 6.100 6.500 6.500-3.700.4-6.100 2.800-6.500 6.500-.4-3.700-2.800-6.100-6.500-6.500 3.700-.4 6.100-2.800 6.500-6.500z",
  close: "M4 4l8 8M12 4l-8 8",
  plus: "M8 3v10M3 8h10",
  back: "M6.500 3.500L2.500 7.500l4 4M2.500 7.500h7a4 4 0 010 8",
  phone: "M5 1.5h6a1 1 0 011 1v11a1 1 0 01-1 1H5a1 1 0 01-1-1v-11a1 1 0 011-1zM7 12.5h2",
  mic: "M8 1.5a2.200 2.200 0 012.200 2.200v3.600a2.200 2.200 0 01-4.400 0V3.700A2.200 2.200 0 018 1.500zM3.500 7.300a4.500 4.500 0 009 0M8 11.800v2.700",
  headset: "M2.500 10V8a5.500 5.500 0 0111 0v2M2.500 9.500h2.500v4H2.500zM11 9.500h2.500v4H11z",
  hangup: "M1.500 9.500c3.600-3.300 9.400-3.300 13 0l-1.600 2-2.400-1v-1.600a7 7 0 00-5 0v1.600l-2.400 1z",
  speaker: "M2 6h2.500L8 3v10L4.500 10H2zM10.500 5.500a3.500 3.500 0 010 5M12.500 3.500a6.300 6.300 0 010 9",
  hash: "M6 2L4.500 14M11.500 2L10 14M2.500 5.500h11.500M2 10.500h11.500",
  gear: "M2 4.500h6.500M11.500 4.500H14M2 11.500h2.500M7.500 11.500H14M10 2.800v3.400M6 9.800v3.400",
}
const SOLID = new Set(["play", "next", "previous"])
const SLASH = "M2.500 2.500l11 11"
let masks = 0

// "mic-off" is "mic" with a slash across it, and a gap cut around the slash so the two stay apart.
export function icon(name, size = 16) {
  const ns = "http://www.w3.org/2000/svg"
  const off = name.endsWith("-off") && SHAPES[name.slice(0, -4)]
  const base = off ? name.slice(0, -4) : name
  const svg = document.createElementNS(ns, "svg")
  const set = (n, o) => Object.entries(o).forEach(([k, v]) => n.setAttribute(k, v))
  const line = (d, more = {}) => {
    const path = document.createElementNS(ns, "path")
    set(path, { d, stroke: "currentColor", "stroke-width": base === "pause" ? 3 : 1.9, "stroke-linecap": "round", "stroke-linejoin": "round", ...more })
    return path
  }
  set(svg, { viewBox: "0 0 16 16", width: size, height: size, "aria-hidden": "true", fill: SOLID.has(base) ? "currentColor" : "none" })
  if (!off) {
    svg.append(line(SHAPES[name]))
    return svg
  }
  const id = `cut${++masks}`
  const mask = document.createElementNS(ns, "mask")
  const all = document.createElementNS(ns, "rect")
  set(mask, { id, maskUnits: "userSpaceOnUse", x: 0, y: 0, width: 16, height: 16 })
  set(all, { x: 0, y: 0, width: 16, height: 16, fill: "#fff" })
  mask.append(all, line(SLASH, { stroke: "#000", "stroke-width": 4.6 }))
  svg.append(mask, line(SHAPES[base], { mask: `url(#${id})` }), line(SLASH))
  return svg
}

// ---------------------------------------------------------------- time
let skew = 0 // server clock minus this device's clock, in seconds
export const syncClock = (now) => (skew = now - Date.now() / 1000)
export const now = () => Date.now() / 1000 + skew

export function duration(seconds) {
  const s = Math.max(0, Math.floor(seconds))
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`
}
export const ago = (t) => (now() - t < 60 ? "just now" : `${duration(now() - t).replace(/ \d+s$/, "")} ago`)

export function sessionTime(s) {
  if (s.turnStarted && !s.turnEnded) return duration(now() - s.turnStarted)
  if (s.turnEnded) return `${duration(s.turnEnded - s.turnStarted)}, ${ago(s.turnEnded)}`
  return ago(s.started)
}

// Elements whose text follows the clock register here.
const clocks = new Map()
export function ticking(node, text) {
  clocks.set(node, text)
  node.textContent = text()
  return node
}
export function tick() {
  for (const [node, text] of clocks) {
    if (!node.isConnected) clocks.delete(node)
    else {
      const t = text()
      if (node.textContent !== t) node.textContent = t
    }
  }
}

// ---------------------------------------------------------------- keyed lists
// Rebuilds only items whose data changed, so scroll positions, focus and button
// states survive updates and a button never moves to another item under a finger.
export function keyed(parent, items, build) {
  const old = new Map([...parent.children].map((c) => [c.dataset.key, c]))
  let at = parent.firstElementChild
  for (const item of items) {
    const json = JSON.stringify(item)
    let node = old.get(item.id)
    if (!node || node.json !== json) {
      const fresh = build(item, node)
      fresh.dataset.key = item.id
      fresh.json = json
      if (node) {
        if (at === node) at = fresh
        node.replaceWith(fresh)
      } else parent.insertBefore(fresh, at)
      node = fresh
    }
    old.delete(item.id)
    if (node === at) at = at.nextElementSibling
    else parent.insertBefore(node, at)
  }
  for (const node of old.values()) node.remove()
}

// ---------------------------------------------------------------- sessions
// `open` shows the session on its own; without it the row unfolds in place.
export function sessionRow(s, previous, open_) {
  const open = previous?.getAttribute("aria-expanded") === "true"
  const row = el(
    "button",
    { class: `session${s.ended ? " ended" : ""}`, "data-state": s.state, "aria-expanded": String(open) },
    el("span", { class: `mark ${s.agent}` }, icon(s.agent, 18)),
    el("span", { class: "who" }, el("span", { class: "project", text: s.project }), el("span", { class: "agent", text: AGENTS[s.agent] })),
    el("span", { class: "side" }, el("span", { class: "state", text: s.ended ? "Closed" : STATES[s.state] }), " ", ticking(el("span", { class: "time num" }), () => sessionTime(s))),
    s.activity && el("span", { class: "activity", text: s.activity }),
    (s.message || s.prompt) && el("span", { class: "message", text: s.message || `You: ${s.prompt}` }),
  )
  const more = el("span", { class: "more", text: `${s.message && s.prompt ? `You asked: ${s.prompt}\n` : ""}${s.cwd}`, hidden: !open })
  row.append(more)
  if (open_) row.removeAttribute("aria-expanded")
  row.addEventListener("click", () => {
    if (open_) return open_(s)
    const show = row.getAttribute("aria-expanded") !== "true"
    row.setAttribute("aria-expanded", String(show))
    more.hidden = !show
  })
  return row
}

// ---------------------------------------------------------------- WhatsApp and Discord
export const closeButton = (label, onclick) => el("button", { class: "close", type: "button", "aria-label": label, onclick }, icon("close", 11))

export const messageRow = (open, close) => (m) =>
  el("div", { class: "closable" },
    el("button", { class: "session", "data-state": "idle", onclick: () => open(m) },
      el("span", { class: `mark ${m.app}` }, icon(m.app, 18)),
      el("span", { class: "who" }, el("span", { class: "project", text: m.who }), el("span", { class: "agent", text: CHATS[m.app] })),
      el("span", { class: "side" }, ticking(el("span", { class: "time num" }), () => ago(m.at))),
      m.text && el("span", { class: "message", text: m.text })),
    closeButton(`Close the message from ${m.who}`, () => close(m)))

// ---------------------------------------------------------------- permission card
const ARM_DELAY = 700 // a card that pops up under a moving finger or cursor must not take that click

// Claude Code's multiple-choice questions.
function questionCard(r, decide) {
  const status = el("div", { class: "warn", role: "status", hidden: true })
  const send = el("button", { class: "allow", text: "Send answer", disabled: true })
  const terminal = el("button", { class: "terminal", text: "Answer in terminal", disabled: true })
  const answers = r.questions.map(() => ({ picked: [], text: "" }))
  let armed = false
  let busy = false
  const refresh = () => {
    send.disabled = !armed || busy || !answers.every((a) => a.picked.length || a.text.trim())
    terminal.disabled = !armed || busy
  }
  const body = el("div", { class: "body questions" })
  r.questions.forEach((q, n) => {
    const a = answers[n]
    const options = q.options.map((o, i) =>
      el("button", { class: "option", "aria-pressed": "false", onclick: () => {
        if (!armed || busy) return
        const had = a.picked.includes(i)
        a.picked = q.multi ? (had ? a.picked.filter((x) => x !== i) : [...a.picked, i]) : had ? [] : [i]
        if (!q.multi && a.picked.length) a.text = other.value = ""
        paint()
      } }, el("span", { class: "label", text: o.label }), o.description && el("span", { class: "description", text: o.description })))
    const other = el("input", { placeholder: "Or write your own answer", "aria-label": "Your own answer", maxlength: "2000", autocomplete: "off" })
    other.addEventListener("input", () => {
      a.text = other.value
      if (!q.multi && a.text.trim()) a.picked = []
      paint()
    })
    const paint = () => {
      options.forEach((node, i) => node.setAttribute("aria-pressed", String(a.picked.includes(i))))
      refresh()
    }
    body.append(el("section", {}, el("h3", { text: q.multi ? "Choose one or more" : "Choose one" }), el("p", { class: "question", text: q.question }), ...options, other))
  })
  const answer = (decision) => async () => {
    busy = true
    refresh()
    const problem = await decide(r.id, decision, decision === "answer" ? answers : undefined)
    if (problem) {
      busy = false
      status.textContent = problem
      status.hidden = false
      refresh()
    }
  }
  send.addEventListener("click", answer("answer"))
  terminal.addEventListener("click", answer("terminal"))
  setTimeout(() => ((armed = true), refresh()), ARM_DELAY)
  return el("article", { class: "ask", "aria-label": `${AGENTS[r.agent]} has a question` },
    el("div", { class: "top" }, el("span", { class: r.agent }, icon(r.agent, 18)), el("h2", { text: r.title }), ticking(el("span", { class: "time num" }), () => duration(now() - r.created)),
      el("span"), el("div", { class: "from", text: `${AGENTS[r.agent]} in ${r.project} (${r.cwd})` })),
    body, status, el("div", { class: "buttons" }, terminal, send))
}

export function askCard(r, decide) {
  if (r.questions) return questionCard(r, decide)
  const body = el("div", { class: "body", tabindex: "0", "aria-label": "Full request" })
  for (const s of r.sections) body.append(el("section", {}, el("h3", { text: s.label }), el("pre", { text: s.text })))
  const status = el("div", { class: "warn", role: "status", hidden: true })
  const allow = el("button", { class: "allow", text: "Allow once", disabled: true })
  const deny = el("button", { class: "deny", text: "Deny", disabled: true })
  const terminal = el("button", { class: "terminal", text: "Answer in terminal", disabled: true })
  let armed = false
  let read = false
  let busy = false

  const refresh = () => {
    if (!read && body.clientHeight && body.scrollTop + body.clientHeight >= body.scrollHeight - 8) read = true
    allow.disabled = !armed || busy || !read || r.tooLarge
    allow.textContent = read || r.tooLarge ? "Allow once" : "Scroll to the end to allow"
    deny.disabled = terminal.disabled = !armed || busy
  }
  const answer = (decision) => async () => {
    busy = true
    refresh()
    const problem = await decide(r.id, decision)
    if (problem) {
      busy = false
      status.textContent = problem
      status.hidden = false
      refresh()
    }
  }
  allow.addEventListener("click", answer("allow"))
  deny.addEventListener("click", answer("deny"))
  terminal.addEventListener("click", answer("terminal"))
  body.addEventListener("scroll", refresh, { passive: true })
  new ResizeObserver(refresh).observe(body)
  setTimeout(() => ((armed = true), refresh()), ARM_DELAY)

  const warnings = [
    r.partial && "OpenCode did not include the full command, only the pattern it matched. Check it in the terminal if you are unsure.",
    r.hidden > 0 && `Contains ${r.hidden} hidden or unusual character${r.hidden > 1 ? "s" : ""}, shown as ⟨U+…⟩.`,
    r.tooLarge && "Too long to review here, so only the beginning is shown. Answer it in the terminal.",
  ].filter(Boolean)
  return el(
    "article",
    { class: "ask", "aria-label": `${AGENTS[r.agent]} asks for permission` },
    el("div", { class: "top" }, el("span", { class: r.agent }, icon(r.agent, 18)), el("h2", { text: r.title }), ticking(el("span", { class: "time num" }), () => duration(now() - r.created)),
      el("span"), el("div", { class: "from", text: `${AGENTS[r.agent]} in ${r.project} (${r.cwd})` })),
    body,
    ...warnings.map((text) => el("div", { class: "warn", text })),
    r.note && el("div", { class: "note", text: `The agent says: ${r.note}` }),
    status,
    el("div", { class: "buttons" }, terminal, deny, allow),
  )
}

// ---------------------------------------------------------------- widgets
const gb = (bytes) => `${(bytes / 1e9).toFixed(bytes < 1e11 ? 1 : 0)} GB`
const level = (v, warn, bad) => (v >= bad ? "bad" : v >= warn ? "warn" : "ok")
const THERMAL = { nominal: "Normal", fair: "Warm", serious: "Hot", critical: "Critical" }

export function meters(sys) {
  const list = [
    { id: "cpu", label: "CPU", value: `${sys.cpu.percent}%`, fill: sys.cpu.percent, sub: `${sys.cpu.cores} threads`, level: level(sys.cpu.percent, 85, 97) },
    { id: "memory", label: "Memory", value: `${sys.memory.percent}%`, fill: sys.memory.percent, sub: `${gb(sys.memory.used)} used`, level: level(sys.memory.percent, 80, 92) },
    { id: "disk", label: "SSD", value: `${sys.disk.percent}%`, fill: sys.disk.percent, sub: `${gb(sys.disk.free)} free`, level: level(sys.disk.percent, 85, 95) },
  ]
  const b = sys.battery
  if (b) list.push({ id: "battery", label: "Battery", value: `${b.percent}%`, fill: b.percent,
    sub: b.plugged ? "Plugged in" : b.secondsLeft ? `${duration(b.secondsLeft)} left` : "On battery", level: b.plugged ? "ok" : level(100 - b.percent, 80, 90) })
  const t = sys.thermal
  if (t) list.push({ id: "thermal", label: "Thermal", value: THERMAL[t.state], fill: t.celsius, sub: t.throttling ? `${t.celsius} °C, throttling` : `${t.celsius} °C`,
    level: { nominal: "ok", fair: "ok", serious: "warn", critical: "bad" }[t.state] })
  return list
}

export function renderMeters(parent, sys) {
  if (!sys) return
  for (const m of meters(sys)) {
    let node = parent.querySelector(`[data-id=${m.id}]`)
    if (!node) {
      node = el("div", { class: "meter", "data-id": m.id }, el("div", { class: "label", text: m.label }), el("div", { class: "value num" }),
        el("div", { class: "bar" }, el("div", { class: "fill" })), el("div", { class: "sub num" }))
      parent.append(node)
    }
    node.dataset.level = m.level
    node.querySelector(".value").textContent = m.value
    node.querySelector(".sub").textContent = m.sub
    node.querySelector(".fill").style.transform = `scaleX(${Math.min(100, m.fill) / 100})`
  }
}

// `open` brings forward the app or page that plays, where the system allows it.
export function renderMedia(parent, media, control, artUrl, open) {
  const json = JSON.stringify(media ?? null)
  if (parent.json === json) return
  parent.json = json
  parent.hidden = !media
  if (!media) return parent.replaceChildren()
  const button = (name, label, action) => el("button", { "aria-label": label, title: label, onclick: () => control(action) }, icon(name))
  const blank = () => el("div", { class: "art" }, icon("note"))
  let art = blank()
  if (media.art) {
    art = el("img", { class: "art", alt: "", src: artUrl(media.art) })
    art.addEventListener("error", () => art.replaceWith(blank()))
  }
  const what = el("div", { class: "what" }, el("div", { class: "title", text: media.title }), el("div", { class: "artist", text: media.artist || (media.playing ? "Playing" : "Paused") }))
  parent.replaceChildren(
    ...(open && media.canOpen ? [el("button", { class: "source", "aria-label": `Show where ${media.title} is playing`, onclick: open }, art, what)] : [art, what]),
    ...[media.previous && button("previous", "Previous", "previous"), button(media.playing ? "pause" : "play", media.playing ? "Pause" : "Play", "toggle"), media.next && button("next", "Next", "next")].filter(Boolean),
  )
}

export const weatherText = (w) => (!w ? "" : w.temp === null ? `${w.city}: no data` : `${w.temp}° ${w.text}`)
