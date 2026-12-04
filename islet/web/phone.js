import { askCard, keyed, renderMedia, renderMeters, sessionRow, syncClock, tick, weatherText } from "./core.js"

const $ = (id) => document.getElementById(id)
let stream = null
let last = 0 // when the computer was last heard from

async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: AbortSignal.timeout(8000) })
  const data = await r.json().catch(() => ({}))
  return { ok: r.ok, status: r.status, error: data.error }
}

async function decide(id, decision, answers) {
  try {
    const r = await post("/api/decide", { id, decision, answers })
    if (r.ok) return null
    if (r.status === 401) start()
    return r.error || "That did not work. Try again."
  } catch {
    return "Your computer did not confirm this. Check the connection, then look whether the request is still here."
  }
}

function online(yes) {
  document.body.classList.toggle("offline", !yes)
  $("offline").hidden = yes
}

function connect() {
  stream?.close()
  stream = new EventSource("/api/events")
  stream.addEventListener("agents", (e) => {
    const data = JSON.parse(e.data)
    last = Date.now()
    online(true)
    syncClock(data.now)
    $("host").textContent = data.host
    keyed($("asks"), data.requests, (r) => askCard(r, decide))
    keyed($("sessions"), data.sessions, sessionRow)
    $("empty").hidden = data.sessions.length > 0
    document.title = data.requests.length ? `(${data.requests.length}) Islet` : "Islet"
  })
  stream.addEventListener("status", (e) => {
    const data = JSON.parse(e.data)
    last = Date.now()
    renderMeters($("meters"), data.system)
    renderMedia($("media"), data.media, (action) => post("/api/media", { action }).catch(() => {}), (v) => `/api/art?v=${v}`)
    $("weather").textContent = weatherText(data.weather)
  })
  stream.onerror = () => {
    online(false)
    // The browser retries dropped connections by itself, but gives up on an error status.
    if (stream.readyState === EventSource.CLOSED) setTimeout(start, 3000)
  }
}

async function start() {
  stream?.close()
  let me
  try {
    me = await (await fetch("/api/me", { signal: AbortSignal.timeout(8000) })).json()
  } catch {
    online(false)
    return setTimeout(start, 3000)
  }
  $("app").hidden = !me.paired
  $("pair").hidden = me.paired
  if (me.paired) return connect()
  $("trust").hidden = !me.secure
  $("tip").hidden = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches
  const code = location.hash.slice(1)
  if (/^[A-Z0-9]{8}$/.test(code)) $("code").value = `${code.slice(0, 4)}-${code.slice(4)}`
}

$("form").addEventListener("submit", async (e) => {
  e.preventDefault()
  const button = e.target.querySelector("button")
  button.disabled = true
  $("problem").textContent = ""
  try {
    const r = await post("/api/pair", { code: $("code").value, name: $("name").value })
    if (r.ok) {
      history.replaceState(null, "", "/")
      await start()
    } else $("problem").textContent = r.error
  } catch {
    $("problem").textContent = "Could not reach your computer. Are both on the same network?"
  }
  button.disabled = false
})

// iOS freezes the page in the background; reconnect for a fresh snapshot on return.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && !$("app").hidden) {
    online(false)
    start()
  }
})
setInterval(() => {
  tick()
  if (!$("app").hidden && last && Date.now() - last > 25000) {
    last = Date.now()
    online(false)
    start()
  }
}, 1000)
start()
