// Runs the OpenCode plugin against a fake Islet socket and fake OpenCode hosts whose
// payloads follow the published 1.19.6 types and the 2.4.4 OpenAPI document.
// node --test tests/test_opencode_plugin.mjs
import assert from "node:assert/strict"
import fs from "node:fs"
import net from "node:net"
import os from "node:os"
import path from "node:path"
import { test } from "node:test"
import { pathToFileURL } from "node:url"

const windows = process.platform === "win32"
const dir = fs.mkdtempSync(path.join(windows ? os.tmpdir() : `/run/user/${process.getuid()}`, "islet-oc-"))
process.env.ISLET_SOCKET = windows ? `\\\\.\\pipe\\${path.basename(dir)}` : path.join(dir, "s")
const copy = path.join(dir, "islet.mjs")
fs.copyFileSync(new URL("../islet/hooks/opencode-islet.js", import.meta.url), copy)
const plugin = (await import(pathToFileURL(copy))).default

const got = []
let answer = null // what Islet replies to a waiting request; null leaves it open
const hung = []
const server = net.createServer((conn) => {
  let data = ""
  conn.setEncoding("utf8")
  conn.on("error", () => {})
  conn.on("data", (c) => {
    data += c
    const at = data.indexOf("\n")
    if (at < 0) return
    const head = JSON.parse(data.slice(0, at))
    const body = data.slice(at + 1)
    if (Buffer.byteLength(body) < head.size) return
    const event = JSON.parse(body)
    got.push(event)
    if (!head.wait) return conn.end()
    if (answer) return conn.end(JSON.stringify({ decision: answer }))
    conn.on("close", () => hung.push(event.request))
  })
})
await new Promise((r) => server.listen(process.env.ISLET_SOCKET, r))
test.after(() => {
  server.close()
  fs.rmSync(dir, { recursive: true })
})
const until = async (check) => {
  for (let i = 0; i < 200; i++) {
    const v = check()
    if (v) return v
    await new Promise((r) => setTimeout(r, 10))
  }
  assert.fail("timed out")
}

function hostV2() {
  const events = []
  let wake = () => {}
  const replies = []
  const sessions = { main: { location: { directory: "/w/app" } }, child: { parentID: "main", location: { directory: "/w/app" } } }
  return {
    replies,
    emit: (type, data) => (events.push({ type, data }), wake()),
    ctx: {
      location: { directory: "/w/app" },
      session: { get: async ({ sessionID }) => sessions[sessionID] },
      permission: { reply: async (r) => void replies.push(r) },
      event: {
        async *subscribe({ signal }) {
          while (!signal.aborted) {
            while (events.length) yield events.shift()
            await new Promise((r) => ((wake = r), signal.addEventListener("abort", r)))
          }
        },
      },
    },
  }
}

test("V2: a subagent's request shows the full command and is answered through the permission API", async () => {
  const h = hostV2()
  const stop = await plugin.setup(h.ctx)
  got.length = 0
  answer = "allow"
  h.emit("session.inbox.enqueued", { sessionID: "main", inboxID: "i", item: { type: "user", payload: { text: "ship it" }, delivery: "queue" } })
  h.emit("session.execution.started", { sessionID: "main" })
  h.emit("session.tool.input.started", { sessionID: "child", assistantMessageID: "m", id: "call1", name: "shell" })
  h.emit("session.tool.called", { sessionID: "child", assistantMessageID: "m", id: "call1", input: { command: "git push && rm -rf dist" }, executed: false })
  h.emit("permission.asked", { id: "per1", sessionID: "child", action: "shell", resources: ["git push"], source: { type: "tool", messageID: "m", id: "call1" } })
  await until(() => h.replies.length)
  assert.deepEqual(h.replies, [{ sessionID: "child", requestID: "per1", decision: "once" }])
  assert.deepEqual(got.map((e) => e.kind), ["prompt", "working", "tool", "permission"])
  const ask = got.at(-1)
  assert.equal(ask.session, "main")
  assert.deepEqual(ask.input, { command: "git push && rm -rf dist", resources: ["git push"] })
  h.emit("session.text.ended", { sessionID: "main", assistantMessageID: "m", ordinal: 0, text: "Shipped." })
  h.emit("session.execution.failed", { sessionID: "main", error: { type: "api", message: "overloaded" } })
  await until(() => got.at(-1).kind === "error")
  assert.equal(got.at(-2).text, "Shipped.")
  assert.equal(got.at(-1).text, "overloaded")
  stop()
})

test("V2: answering in OpenCode withdraws the request from Islet", async () => {
  const h = hostV2()
  const stop = await plugin.setup(h.ctx)
  answer = null
  h.emit("permission.asked", { id: "per2", sessionID: "main", action: "edit", resources: ["a.txt"] })
  await until(() => got.some((e) => e.request === "per2"))
  h.emit("permission.replied", { sessionID: "main", requestID: "per2", reply: "reject" })
  await until(() => hung.includes("per2"))
  assert.equal(h.replies.length, 0)
  stop()
})

test("V1: turn, denial and error", async () => {
  const replies = []
  const hooks = await plugin.server({
    directory: "/w/app",
    client: { session: { get: async () => ({ data: { directory: "/w/app" } }) }, postSessionIdPermissionsPermissionId: async (r) => void replies.push(r) },
  })
  const emit = (type, properties) => hooks.event({ event: { type, properties } })
  got.length = 0
  answer = "deny"
  await hooks["chat.message"]({ sessionID: "s" }, { message: {}, parts: [{ type: "text", text: "hi" }] })
  await emit("session.status", { sessionID: "s", status: { type: "busy" } })
  await hooks["tool.execute.before"]({ tool: "bash", sessionID: "s", callID: "c" }, { args: { command: "make clean" } })
  await emit("permission.asked", { id: "p", sessionID: "s", permission: "bash", patterns: ["make clean"], metadata: {}, always: [], tool: { messageID: "m", callID: "c" } })
  await until(() => replies.length)
  assert.deepEqual(replies, [{ path: { id: "s", permissionID: "p" }, body: { response: "reject" } }])
  assert.equal(got.find((e) => e.kind === "permission").input.command, "make clean")
  await emit("message.part.updated", { part: { sessionID: "s", type: "text", text: "Stopped.", time: { start: 1, end: 2 } } })
  await emit("session.idle", { sessionID: "s" })
  await until(() => got.at(-1).kind === "finished")
  assert.deepEqual(got.map((e) => e.kind), ["prompt", "working", "tool", "permission", "message", "finished"])
  await hooks.dispose()
})

test("nothing breaks while Islet is not running", async () => {
  const path_ = process.env.ISLET_SOCKET
  if (windows) process.env.ISLET_SOCKET = `${path_}-off` // pipes cannot be renamed
  else fs.renameSync(path_, `${path_}.off`)
  const h = hostV2()
  const stop = await plugin.setup(h.ctx)
  h.emit("permission.asked", { id: "per3", sessionID: "main", action: "edit", resources: ["a"] })
  await new Promise((r) => setTimeout(r, 150))
  assert.equal(h.replies.length, 0)
  stop()
  if (windows) process.env.ISLET_SOCKET = path_
  else fs.renameSync(`${path_}.off`, path_)
})
