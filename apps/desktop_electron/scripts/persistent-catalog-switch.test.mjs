import assert from 'node:assert/strict'
import { test } from 'node:test'
import { runCatalogSiteWindows } from './persistent-catalog-switch.mjs'

const a = '9007199254740993'
const b = '9007199254740994'

function scenario(actions, failures = new Map(), closeFailure) {
  const events = []
  let count = 0
  let live
  const run = runCatalogSiteWindows({
    isStopping: () => false,
    launch: async (request = a) => {
      assert.equal(live, undefined)
      events.push(['launch', request])
      if (failures.has(count++)) throw failures.get(count - 1)
      live = request
      return { siteId: request, siteChoices: [a, b], close: async () => {
        events.push(['close', request])
        if (request === closeFailure) throw new Error('unconfirmed closure')
        live = undefined
      } }
    },
    present: async session => {
      assert.equal(live, session.siteId)
      events.push(['window', session.siteId])
      return actions.shift()
    },
  })
  return { run, events }
}

test('A→B→A retires each window and child before next launch', async () => {
  const { run, events } = scenario([b, a, undefined])
  await run
  assert.deepEqual(events, [a, b, a].flatMap(site => [['launch', site], ['window', site], ['close', site]]))
})

test('unsafe request or prior child failure never starts another owner', async () => {
  const wrong = scenario(['1'])
  const stuck = scenario([b], new Map(), a)
  await assert.rejects(wrong.run, /Unapproved/)
  await assert.rejects(stuck.run, /unconfirmed/)
  for (const { events } of [wrong, stuck]) assert.deepEqual(events, [['launch', a], ['window', a], ['close', a]])
})

test('recover prior site with fresh readiness only when failed candidate is proven closed', async () => {
  const safe = scenario([b, undefined], new Map([[1, { childClosed: true }]]))
  await safe.run
  assert.deepEqual(safe.events, [['launch', a], ['window', a], ['close', a], ['launch', b],
    ['launch', a], ['window', a], ['close', a]])
  const unsafe = scenario([b, undefined], new Map([[1, { childClosed: false }]]))
  await assert.rejects(unsafe.run)
  assert.deepEqual(unsafe.events, [['launch', a], ['window', a], ['close', a], ['launch', b]])
})
