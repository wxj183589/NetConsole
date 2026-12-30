import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { loadConfigFromFile } from 'vite'

const legacy = {
  app_version: 'v1.5.29', product_version: '1.5.29', file_version: '1.5.29.4',
  git_commit_full: 'a'.repeat(40), git_commit_short: 'a'.repeat(8),
  frontend_commit: 'a'.repeat(40), backend_commit: 'a'.repeat(40),
  build_time_utc: '2026-12-22T00:00:00Z', build_dirty: false,
  build_source: 'git-release', build_number: 4, published: false,
}
const v2 = '1.6.0-dev.0'

async function readPlugin(mode) {
  const result = await loadConfigFromFile({ command: 'build', mode },
    fileURLToPath(new URL('./vite.config.ts', import.meta.url)))
  const plugin = result.config.plugins.find((value) => value.name === 'netconsole-desktop-renderer-build-meta')
  assert.ok(plugin)
  return plugin
}

function renderMetadata(plugin) {
  let emitted
  plugin.generateBundle.call({ emitFile(value) { emitted = value } })
  assert.equal(emitted.fileName, 'desktop-renderer-build-meta.json')
  return JSON.parse(emitted.source)
}

test('real Vite build hook uses the invocation version for each product profile', async () => {
  const previous = process.env.NETCONSOLE_BUILD_METADATA_JSON
  try {
    process.env.NETCONSOLE_BUILD_METADATA_JSON = JSON.stringify(legacy)
    const originalHtml = await readFile(new URL('./index.html', import.meta.url), 'utf8')
    const legacyPlugin = await readPlugin('production')
    const legacyMeta = renderMetadata(legacyPlugin)
    for (const [key, value] of Object.entries(legacy)) assert.equal(legacyMeta[key], value)
    assert.equal(legacyMeta.build_id, `${legacy.app_version}+${legacy.git_commit_full}`)
    assert.equal(legacyPlugin.transformIndexHtml(originalHtml), originalHtml)

    const productPlugin = await readPlugin('v2-product')
    assert.throws(() => renderMetadata(productPlugin), /统一构建元数据不一致/u)
    const v2Invocation = { ...legacy, app_version: v2, product_version: v2, file_version: `${v2}.${legacy.build_number}` }
    process.env.NETCONSOLE_BUILD_METADATA_JSON = JSON.stringify(v2Invocation)
    const productMeta = renderMetadata(productPlugin)
    assert.equal(productMeta.app_version, v2)
    assert.equal(productMeta.product_version, v2)
    assert.equal(productMeta.file_version, `${v2}.${legacy.build_number}`)
    assert.equal(productMeta.build_id, `${v2}+${legacy.git_commit_full}`)
    for (const key of ['git_commit_full', 'git_commit_short', 'frontend_commit', 'backend_commit',
      'build_time_utc', 'build_dirty', 'build_source', 'build_number', 'published']) {
      assert.equal(productMeta[key], legacy[key])
    }
    const productHtml = productPlugin.transformIndexHtml(originalHtml)
    assert.match(productHtml.html, /<title>NetConsole V2 1\.6\.0-dev\.0<\/title>/u)
    assert.deepEqual(productHtml.tags, [{ tag: 'meta', attrs: {
      name: 'nc-renderer-build', content: productMeta.build_id, 'data-time': productMeta.build_time_utc,
    } }])
    assert.deepEqual(JSON.parse(process.env.NETCONSOLE_BUILD_METADATA_JSON), v2Invocation)

    process.env.NETCONSOLE_BUILD_METADATA_JSON = JSON.stringify({ ...v2Invocation, frontend_commit: 'b'.repeat(40) })
    assert.deepEqual(renderMetadata(productPlugin), productMeta)
    const mismatchedProductPlugin = await readPlugin('v2-product')
    assert.throws(() => renderMetadata(mismatchedProductPlugin), /统一构建元数据不一致/u)
  } finally {
    if (previous === undefined) delete process.env.NETCONSOLE_BUILD_METADATA_JSON
    else process.env.NETCONSOLE_BUILD_METADATA_JSON = previous
  }
})


test('V2 direct Renderer build without an injected backend manifest still derives the current Git identity', async () => {
  const previous = process.env.NETCONSOLE_BUILD_METADATA_JSON
  try {
    delete process.env.NETCONSOLE_BUILD_METADATA_JSON
    const plugin = await readPlugin('v2-product')
    const metadata = renderMetadata(plugin)
    assert.equal(metadata.app_version, v2)
    assert.match(metadata.git_commit_full, /^[0-9a-f]{40}$/u)
    assert.equal(metadata.frontend_commit, metadata.git_commit_full)
    assert.equal(metadata.backend_commit, metadata.git_commit_full)
    assert.equal(metadata.build_id, `${v2}+${metadata.git_commit}`)
    assert.equal(metadata.build_source, 'git-development')
  } finally {
    if (previous === undefined) delete process.env.NETCONSOLE_BUILD_METADATA_JSON
    else process.env.NETCONSOLE_BUILD_METADATA_JSON = previous
  }
})
