import assert from 'node:assert/strict'
import test from 'node:test'
import { createPersistentShellScope } from './persistent-shell-scope.mjs'

test('persistent shell accepts only exact initial owned frame and same frame SPA history updates', () => {
  const origin = 'http://127.0.0.1:50001'
  const target = origin + '/network/devices?persistent_catalog=1&v2_product=1'
  const frame = { url: target }
  const contents = { mainFrame: frame }
  let destroyed = false
  const window = { isDestroyed: () => destroyed, webContents: contents }
  const trusted = event => event.sender === contents && event.senderFrame === contents.mainFrame
    && new URL(event.senderFrame.url).origin === origin
  const scope = createPersistentShellScope(window, target, trusted)
  const event = { sender: contents, senderFrame: frame }
  frame.url = origin + '/tasks'
  assert.equal(scope.bindRuntime(event), false)
  frame.url = target
  assert.equal(scope.allowed(event), false)
  assert.equal(scope.bindRuntime({ sender: {}, senderFrame: frame }), false)
  assert.equal(scope.bindRuntime({ sender: contents, senderFrame: { url: target } }), false)
  assert.equal(scope.bindRuntime(event), true)
  frame.url = origin + '/tasks'
  assert.equal(scope.bindRuntime(event), true)
  assert.equal(scope.allowed(event), true)
  frame.url = 'http://127.0.0.1:50002/tasks'
  assert.equal(scope.allowed(event), false)
  frame.url = target
  contents.mainFrame = { url: target }
  assert.equal(scope.bindRuntime({ sender: contents, senderFrame: contents.mainFrame }), false)
  contents.mainFrame = frame
  destroyed = true
  assert.equal(scope.allowed(event), false)
})
