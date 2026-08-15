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

test("heroText describes the connected config", () => {
  const hero = Model.heroText({
    ok: true, active: "alpha",
    configs: [{ name: "alpha", state: "connected", since: 0, bytesIn: 2048, bytesOut: 1024 }]
  })
  assert.ok(hero.includes("alpha"))
  assert.ok(hero.includes("2.0 KB"))
})

test("heroText says Disconnected when nothing is up", () => {
  assert.strictEqual(Model.heroText({ ok: true, active: null, configs: [] }), "Disconnected")
})
