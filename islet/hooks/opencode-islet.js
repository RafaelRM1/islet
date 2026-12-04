// Islet plugin for OpenCode. One file for both plugin APIs, as described in
// https://opencode.ai/docs/build/plugins/migrate-v1 ("Support V1 and V2 from one package"):
// OpenCode 2.x calls setup(), OpenCode 1.18.29+ calls server().
//
// It reports session events to Islet's Unix socket (a named pipe on Windows) and, when you answer a permission
// request in Islet, replies through OpenCode's own permission API. If Islet is not
// running, nothing happens and OpenCode's prompt works as usual.
import fs from "node:fs"
import net from "node:net"
import os from "node:os"
import path from "node:path"

function socketPath() {
  if (process.env.ISLET_SOCKET) return process.env.ISLET_SOCKET
  if (process.platform !== "win32") return `/run/user/${process.getuid()}/islet/islet.sock`
  // On Windows it is a named pipe with a new name at every start of Islet.
  const local = process.env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local")
  try {
    return fs.readFileSync(path.join(local, "Islet", "pipe"), "utf8").trim()
  } catch {
    return "\\\\.\\pipe\\islet-not-running"
  }
}

function connect(event, wait) {
  const body = Buffer.from(JSON.stringify(event))
  const conn = net.createConnection(socketPath())
  conn.on("error", () => {})
  conn.write(JSON.stringify({ agent: "opencode", wait, size: body.length }) + "\n")
  conn.write(body)
  return conn
}

function createReporter() {
  // Events go out one at a time: each waits for the previous to be recorded.
  let queue = Promise.resolve()
  const pending = new Map()

  const send = (event) => {
    queue = queue.then(
      () =>
        new Promise((resolve) => {
          const conn = connect(event, false)
          const timer = setTimeout(() => conn.destroy(), 1000)
          conn.resume()
          conn.on("close", () => {
            clearTimeout(timer)
            resolve()
          })
        }),
    )
    return queue
  }

  // Holds the request open in Islet until it is answered there or in OpenCode.
  const ask = (event, reply) => {
    queue.then(() => {
      if (pending.get(event.request) === "settled") return pending.delete(event.request)
      const conn = connect(event, true)
      pending.set(event.request, conn)
      let data = ""
      conn.setEncoding("utf8")
      conn.on("data", (chunk) => (data += chunk))
      conn.on("close", async () => {
        if (pending.get(event.request) === conn) pending.delete(event.request)
        let decision
        try {
          decision = JSON.parse(data).decision
        } catch {
          return // no decision: OpenCode's own prompt stays in charge
        }
        if (decision !== "allow" && decision !== "deny") return
        // Another plugin instance, or you in the TUI, may have answered already.
        await Promise.resolve(reply(decision === "allow" ? "once" : "reject")).catch(() => {})
      })
    })
  }

  const settled = (request) => {
    const conn = pending.get(request)
    if (conn && conn !== "settled") {
      pending.delete(request)
      conn.destroy()
    } else {
      pending.set(request, "settled")
      setTimeout(() => pending.get(request) === "settled" && pending.delete(request), 5000).unref?.()
    }
  }

  const close = () => {
    for (const conn of pending.values()) if (conn !== "settled") conn.destroy()
    pending.clear()
  }
  return { send, ask, settled, close }
}

// Remembers the full input of recent tool calls, so a permission card can show the
// whole command and not only the pattern OpenCode matched.
function createCalls() {
  const calls = new Map()
  return {
    get: (id) => calls.get(id) ?? {},
    set(id, value) {
      calls.set(id, { ...calls.get(id), ...value })
      if (calls.size > 200) calls.delete(calls.keys().next().value)
    },
  }
}

// Subagents run in child sessions. Report them as part of the session you started.
function createSessions(load, fallbackDirectory) {
  const known = new Map()
  const info = (id) => {
    if (!known.has(id))
      known.set(
        id,
        Promise.resolve()
          .then(() => load(id))
          .catch(() => {
            known.delete(id)
            return undefined
          }),
      )
    return known.get(id)
  }
  return async (id) => {
    let root = id
    let data = await info(id)
    for (let depth = 0; data?.parentID && depth < 8; depth++) {
      root = data.parentID
      data = await info(root)
    }
    return { session: root, cwd: data?.directory || fallbackDirectory, child: root !== id }
  }
}

const permissionInput = (input, resources, metadata) => ({
  ...(input && typeof input === "object" ? input : {}),
  ...(resources?.length ? { resources } : {}),
  ...(!input && metadata && Object.keys(metadata).length ? { details: metadata } : {}),
})

// ---------------------------------------------------------------- OpenCode 2.x
async function setup(ctx) {
  const report = createReporter()
  const calls = createCalls()
  const controller = new AbortController()
  const locate = createSessions(async (sessionID) => {
    const s = await ctx.session.get({ sessionID })
    return { parentID: s.parentID, directory: s.location?.directory }
  }, ctx.location?.directory)

  const on = async (event) => {
    const d = event.data
    const sessionID = d?.sessionID ?? d?.form?.sessionID
    if (!sessionID) return
    if (event.type === "permission.replied") return report.settled(d.requestID)
    if (event.type === "session.tool.input.started") return calls.set(d.id, { tool: d.name })
    if (event.type === "session.tool.called") calls.set(d.id, { input: d.input })
    if (event.type === "session.deleted") return report.send({ kind: "ended", session: sessionID })

    const { session, cwd, child } = await locate(sessionID)
    const send = (kind, extra) => report.send({ kind, session, cwd, ...extra })
    switch (event.type) {
      case "permission.asked": {
        const call = calls.get(d.source?.id)
        return report.ask(
          {
            kind: "permission",
            session,
            cwd,
            request: d.id,
            tool: d.action,
            input: permissionInput(call.input, d.resources, d.metadata),
          },
          (decision) => ctx.permission.reply({ sessionID, requestID: d.id, decision }),
        )
      }
      case "session.tool.called":
        return send("tool", { tool: calls.get(d.id).tool ?? "tool", input: d.input })
      case "form.created":
        return send("waiting", { text: d.form.title })
      case "form.replied":
      case "form.cancelled":
        return send("working")
    }
    if (child) return // the parent session reports its own turn and messages
    switch (event.type) {
      case "session.execution.started":
        return send("working")
      case "session.inbox.enqueued":
        if (d.item?.type === "user") {
          const text = d.item.payload?.text ?? d.item.payload?.prompt?.text
          if (typeof text === "string") return send("prompt", { text })
        }
        return
      case "session.text.ended":
        return send("message", { text: d.text })
      case "session.execution.succeeded":
        return send("finished")
      case "session.execution.interrupted":
        return send("interrupted")
      case "session.execution.failed":
        return send("error", { text: d.error?.message })
    }
  }

  const types = [
    "permission.asked",
    "permission.replied",
    "form.created",
    "form.replied",
    "form.cancelled",
    "session.deleted",
    "session.inbox.enqueued",
    "session.execution.started",
    "session.execution.succeeded",
    "session.execution.failed",
    "session.execution.interrupted",
    "session.text.ended",
    "session.tool.input.started",
    "session.tool.called",
  ]
  void (async () => {
    try {
      // Handled in order: a permission request must find the tool call before it.
      for await (const event of ctx.event.subscribe({ types, signal: controller.signal }))
        await on(event).catch(() => {})
    } catch {
      // stream aborted on unload
    }
  })()
  return () => {
    controller.abort()
    report.close()
  }
}

// ---------------------------------------------------------------- OpenCode 1.x
async function server({ client, directory }) {
  const report = createReporter()
  const calls = createCalls()
  const locate = createSessions(async (id) => {
    const { data } = await client.session.get({ path: { id } })
    return { parentID: data?.parentID, directory: data?.directory }
  }, directory)

  return {
    "chat.message": async (input, output) => {
      const { session, cwd, child } = await locate(input.sessionID)
      const text = output.parts
        .filter((p) => p.type === "text" && !p.synthetic)
        .map((p) => p.text)
        .join("\n")
      if (!child) report.send({ kind: "prompt", session, cwd, text })
    },
    "tool.execute.before": async (input, output) => {
      calls.set(input.callID, { tool: input.tool, input: output.args })
      const { session, cwd } = await locate(input.sessionID)
      report.send({ kind: "tool", session, cwd, tool: input.tool, input: output.args })
    },
    event: async ({ event }) => {
      const d = event.properties
      const sessionID = d?.sessionID ?? d?.part?.sessionID ?? (event.type === "session.deleted" ? d?.info?.id : undefined)
      if (!sessionID) return
      if (event.type === "permission.replied") return report.settled(d.requestID ?? d.permissionID)
      if (event.type === "session.deleted") return void report.send({ kind: "ended", session: sessionID })
      const { session, cwd, child } = await locate(sessionID)
      const send = (kind, extra) => void report.send({ kind, session, cwd, ...extra })
      switch (event.type) {
        case "permission.asked":
          return report.ask(
            {
              kind: "permission",
              session,
              cwd,
              request: d.id,
              tool: d.permission,
              input: permissionInput(calls.get(d.tool?.callID).input, d.patterns, d.metadata),
            },
            (response) =>
              client.postSessionIdPermissionsPermissionId({
                path: { id: sessionID, permissionID: d.id },
                body: { response },
              }),
          )
        case "question.asked":
          return send("waiting", { text: d.questions?.[0]?.question })
        case "question.replied":
        case "question.rejected":
          return send("working")
      }
      if (child) return
      switch (event.type) {
        case "session.status":
          if (d.status.type === "busy") return send("working")
          return
        case "session.idle":
          return send("finished")
        case "session.error":
          if (d.error?.name === "MessageAbortedError") return send("interrupted")
          return send("error", { text: d.error?.data?.message ?? d.error?.name })
        case "message.part.updated":
          if (d.part.type === "text" && d.part.time?.end && !d.part.synthetic) return send("message", { text: d.part.text })
      }
    },
    dispose: async () => report.close(),
  }
}

export default { id: "islet", setup, server }
