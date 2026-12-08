import { defineConfig } from '@playwright/test'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'
import { resolveTestArtifactPath } from '../../../desktop_electron/scripts/dev-runtime.mjs'

const evidence = process.env.NETCONSOLE_UI0_EVIDENCE || resolveTestArtifactPath('_evidence', 'ui-0')
process.env.NETCONSOLE_UI0_EVIDENCE = evidence
export default defineConfig({
  testDir: '.',
  testMatch: 'ui-0.pw.ts',
  outputDir: resolve(evidence, 'run'),
  reporter: [['list'], ['json', { outputFile: resolve(evidence, 'results.json') }]],
  workers: 1,
  use: {
    baseURL: 'http://127.0.0.1:4180',
    browserName: 'chromium',
    launchOptions: { executablePath: process.env.NETCONSOLE_CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe' },
    trace: 'retain-on-failure',
  },
  projects: [
    { name:'1920x1080', use:{ viewport:{ width:1920, height:1080 } } },
    { name:'2560x1440', use:{ viewport:{ width:2560, height:1440 } } },
  ],
  webServer: {
    cwd:fileURLToPath(new URL('../..', import.meta.url)),
    command:'pnpm exec vite preview --config prototypes/ui-0/vite.config.ts',
    url:'http://127.0.0.1:4180/',
    reuseExistingServer:false,
  },
})
