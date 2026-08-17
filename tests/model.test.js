const test = require("node:test")
const assert = require("node:assert")
const Model = require("../Model.js")

test("parseStatus reads a good payload", () => {
  const raw = JSON.stringify({
    ok: true, dirExists: true, fingerprint: "abc", active: "alpha",
    configs: [{ name: "alpha", state: "connected" }]
  })
  const parsed = Model.parseStatus(raw)
  assert.strictEqual(parsed.ok, true)
  assert.strictEqual(parsed.active, "alpha")
  assert.strictEqual(parsed.configs.length, 1)
})

test("parseStatus survives garbage instead of throwing", () => {
  const parsed = Model.parseStatus("Traceback (most recent call last):")
  assert.strictEqual(parsed.ok, false)
  assert.strictEqual(parsed.configs.length, 0)
  assert.ok(parsed.error.length > 0)
})

test("parseStatus survives empty output", () => {
  assert.strictEqual(Model.parseStatus("").ok, false)
})

test("parseStatus passes a helper failure through", () => {
  const parsed = Model.parseStatus(JSON.stringify({ ok: false, reason: "unavailable", error: "no bus" }))
  assert.strictEqual(parsed.ok, false)
  assert.strictEqual(parsed.reason, "unavailable")
  assert.strictEqual(parsed.error, "no bus")
})

test("parseStatus does not throw on null input", () => {
  assert.doesNotThrow(() => Model.parseStatus("null"))
  const parsed = Model.parseStatus("null")
  assert.strictEqual(parsed.ok, false)
})

test("parseSync surfaces the first failure", () => {
  const raw = JSON.stringify({
    ok: true, imported: ["beta"], updated: [], removed: [],
    failed: [{ file: "alpha.ovpn", error: "parse error on line 4" }]
  })
  const parsed = Model.parseSync(raw)
  assert.strictEqual(parsed.ok, true)
  assert.deepStrictEqual(parsed.imported, ["beta"])
  assert.strictEqual(parsed.firstError, "alpha.ovpn: parse error on line 4")
})

test("parseSync reports nothing when everything worked", () => {
  const parsed = Model.parseSync(JSON.stringify({ ok: true, imported: [], failed: [] }))
  assert.strictEqual(parsed.firstError, "")
})

test("parseSync does not throw on null input", () => {
  assert.doesNotThrow(() => Model.parseSync("null"))
  const parsed = Model.parseSync("null")
  assert.strictEqual(parsed.ok, false)
})

test("stateLabel names each state", () => {
  assert.strictEqual(Model.stateLabel("connected", false), "Connected")
  assert.strictEqual(Model.stateLabel("connecting", false), "Connecting…")
  assert.strictEqual(Model.stateLabel("disconnected", false), "Off")
  assert.strictEqual(Model.stateLabel("error", false), "Failed")
  assert.strictEqual(Model.stateLabel("auth-required", true), "Needs credentials")
})

test("stateLabel says what a browser sign-in is waiting for", () => {
  assert.strictEqual(Model.stateLabel("connecting", false, true), "Sign in in browser…")
  // A profile that genuinely cannot be connected still says so first.
  assert.strictEqual(Model.stateLabel("auth-required", true, true), "Needs credentials")
  assert.strictEqual(Model.stateLabel("connected", false, false), "Connected")
})

test("formatBytes is human readable", () => {
  assert.strictEqual(Model.formatBytes(0), "0 B")
  assert.strictEqual(Model.formatBytes(2048), "2.0 KB")
  assert.strictEqual(Model.formatBytes(5 * 1024 * 1024), "5.0 MB")
})

test("formatDuration is compact", () => {
  assert.strictEqual(Model.formatDuration(45), "45s")
  assert.strictEqual(Model.formatDuration(90), "1m")
  assert.strictEqual(Model.formatDuration(3700), "1h 1m")
})

const connectedPayload = {
  ok: true, active: "alpha",
  configs: [{ name: "alpha", state: "connected", since: 0, bytesIn: 2048, bytesOut: 1024 }]
}

test("heroText names the connected config without its traffic", () => {
  // The title is one elided line. Traffic lives in heroMeta so a long
  // profile name can never cut the counters mid-number.
  const hero = Model.heroText(connectedPayload)
  assert.ok(hero.includes("alpha"))
  assert.ok(hero.includes("Connected"))
  assert.ok(!hero.includes("KB"))
})

test("heroMeta carries the traffic counters", () => {
  const meta = Model.heroMeta(connectedPayload)
  assert.ok(meta.includes("2.0 KB"))
  assert.ok(meta.includes("1.0 KB"))
})

test("heroMeta is empty unless a tunnel is actually up", () => {
  assert.strictEqual(Model.heroMeta({ ok: true, active: null, configs: [] }), "")
  assert.strictEqual(Model.heroMeta({
    ok: true, active: "alpha",
    configs: [{ name: "alpha", state: "connecting", bytesIn: 5, bytesOut: 5 }]
  }), "")
})

test("heroText says Disconnected when nothing is up", () => {
  assert.strictEqual(Model.heroText({ ok: true, active: null, configs: [] }), "Disconnected")
})
