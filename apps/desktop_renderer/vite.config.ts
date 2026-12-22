import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'

import { configDefaults, defineConfig } from 'vitest/config'
import type { Plugin } from 'vite'
import vue from '@vitejs/plugin-vue'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components/vite'
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers'

const projectRoot = fileURLToPath(new URL('../..', import.meta.url))
const versionSource = readFileSync(resolve(projectRoot, 'src/netconsole/core/version.py'), 'utf8')
const legacyAppVersion = versionSource.match(/^APP_VERSION\s*=\s*["']([^"']+)["']/m)?.[1]
const elementPlusComponents = fileURLToPath(new URL('./node_modules/element-plus/es/components/', import.meta.url))
const elementPlusStyles = readdirSync(elementPlusComponents, { withFileTypes: true })
  .filter((entry) => entry.isDirectory() && existsSync(resolve(elementPlusComponents, entry.name, 'style/css.mjs')))
  .map((entry) => `element-plus/es/components/${entry.name}/style/css`)
const navigationSchemaVersion = 1
const elementPlusResolver = ElementPlusResolver({ importStyle: process.env.VITEST ? false : 'css' })

function vuePlugin(): Plugin {
  const plugin = vue()
  if (!process.env.VITEST || !plugin.transform || typeof plugin.transform === 'function') return plugin
  const transform = plugin.transform
  plugin.transform = {
    ...transform,
    handler(code, id, options) {
      return transform.handler.call(this, code, id, {
        moduleType: options?.moduleType ?? 'js',
        ...options,
        ssr: false,
      })
    },
  }
  return plugin
}

const v2ProductVersion = versionSource.match(/^V2_PRODUCT_VERSION\s*=\s*["']([^"']+)["']/m)?.[1]
if (!legacyAppVersion || !v2ProductVersion) {
  throw new Error('无法从 src/netconsole/core/version.py 读取独立产品版本')
}

function gitOutput(args: string[]): string {
  return execFileSync('git', ['-C', projectRoot, ...args], { encoding: 'utf8' }).trim()
}

interface BuildMetadata {
  app_version: string
  git_commit_full: string
  git_commit_short: string
  build_time_utc: string
  build_dirty: boolean
  build_source: string
  frontend_commit: string
  backend_commit: string
  product_version: string
  build_number: number
  file_version: string
  published: boolean
}

function currentBuildMetadata(appVersion: string): BuildMetadata {
  const override = process.env.NETCONSOLE_BUILD_METADATA_JSON?.trim()
  if (override) {
    const metadata = JSON.parse(override) as BuildMetadata
    if (
      metadata.app_version !== legacyAppVersion
      || metadata.frontend_commit !== metadata.git_commit_full
      || metadata.backend_commit !== metadata.git_commit_full
      || metadata.git_commit_short !== metadata.git_commit_full.slice(0, 8)
      || metadata.product_version !== legacyAppVersion!.replace(/^v/i, '')
      || metadata.file_version !== `${metadata.product_version}.${metadata.build_number}`
    ) throw new Error('统一构建元数据不一致')
    // The backend build invocation still carries its legacy PE/runtime
    // version. Only the renderer's version identity is selected by mode.
    // Every commit/time/dirty/published field comes from the same invocation.
    const productVersion = appVersion.replace(/^v/i, '')
    return {
      ...metadata,
      app_version: appVersion,
      product_version: productVersion,
      file_version: `${productVersion}.${metadata.build_number}`,
    }
  }
  const revision = gitOutput(['rev-parse', 'HEAD'])
  const dirty = Boolean(gitOutput(['status', '--porcelain', '--untracked-files=normal']))
  return {
    app_version: appVersion!,
    git_commit_full: revision,
    git_commit_short: revision.slice(0, 8),
    build_time_utc: new Date().toISOString(),
    build_dirty: dirty,
    build_source: 'git-development',
    frontend_commit: revision,
    backend_commit: revision,
    product_version: appVersion!.replace(/^v/i, ''),
    build_number: Number(process.env.NETCONSOLE_BUILD_NUMBER || 0),
    file_version: `${appVersion!.replace(/^v/i, '')}.${Number(process.env.NETCONSOLE_BUILD_NUMBER || 0)}`,
    published: process.env.NETCONSOLE_PUBLISHED === '1',
  }
}

function desktopRendererBuildMetaPlugin(appVersion: string): Plugin {
  return {
    name: 'netconsole-desktop-renderer-build-meta',
    apply: 'build',
    transformIndexHtml(html) {
      return appVersion === v2ProductVersion
        ? html.replace(/<title>[^<]*<\/title>/, `<title>NetConsole V2 ${appVersion}</title>`)
        : html
    },
    generateBundle() {
      const buildMetadata = currentBuildMetadata(appVersion)
      const buildIdentity = buildMetadata.build_dirty
        ? `${buildMetadata.git_commit_full}-dirty`
        : buildMetadata.git_commit_full
      const metadata = {
        ...buildMetadata,
        git_commit: buildIdentity,
        build_time: buildMetadata.build_time_utc,
        navigation_schema_version: navigationSchemaVersion,
        build_id: `${appVersion}+${buildIdentity}`,
      }
      this.emitFile({
        type: 'asset',
        fileName: 'desktop-renderer-build-meta.json',
        source: JSON.stringify(metadata, null, 2) + '\n',
      })
    },
  }
}

export default defineConfig(({ mode }) => ({
  test: {
    // Keep wall-clock performance assertions comparable on shared development hosts.
    maxWorkers: 2,
    exclude: [...configDefaults.exclude, 'tests/visual/e2e/**'],
    server: { deps: { inline: ['element-plus', '@element-plus/icons-vue'] } },
  },
  plugins: [
    vuePlugin(),
    AutoImport({
      resolvers: [elementPlusResolver],
      dts: false,
    }),
    Components({
      resolvers: [elementPlusResolver],
      dts: false,
    }),
    desktopRendererBuildMetaPlugin(mode === 'v2-product' ? v2ProductVersion! : legacyAppVersion!),
  ],
  optimizeDeps: {
    // Auto-imported styles from lazy routes must be discovered before navigation.
    include: ['element-plus/es', ...elementPlusStyles],
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    fs: { allow: [projectRoot] },
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/ws': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
      },
    },
  },
}))
