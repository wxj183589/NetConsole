// @vitest-environment happy-dom
import { execFileSync } from 'node:child_process'
import { resolve } from 'node:path'
import { expect, it, vi } from 'vitest'
import { listIntegerInventory } from '../api/v2DeviceInventory'
import { getIntegerUnattendedStatus } from '../api/v2IntegerUnattended'
import { getImportedQuickPingHistory } from '../api/v2ImportedQuickPingHistory'
import { apiRequest } from '../api/client'

vi.mock('../api/client', () => ({ apiRequest: vi.fn() }))

it('matches scoped native read requests to actual Python GET decorators', async () => {
  const root = resolve(__dirname, '../../../../src/netconsole/backend')
  const decorators = execFileSync(process.env.PYTHON || 'python', ['-c', `
import ast, pathlib
for name in ("v2_persistent_catalog", "v2_persistent_unattended"):
    tree = ast.parse(pathlib.Path(name + ".py").read_text(encoding="utf-8"))
    prefix = next((n.value.value for n in tree.body if isinstance(n, ast.Assign)
                   and getattr(n.targets[0], "id", "") == "_PATH"), "")
    for fn in ast.walk(tree):
        for d in getattr(fn, "decorator_list", []):
            if isinstance(d, ast.Call) and ast.unparse(d.func) == "app.get":
                path = d.args[0]
                if isinstance(path, ast.Constant):
                    print(path.value)
                elif isinstance(path, ast.JoinedStr):
                    print(ast.unparse(path)[2:-1].replace("{_PATH}", prefix))
`], { cwd: root, encoding: 'utf8' }).split(/\r?\n/)
  const request = vi.mocked(apiRequest)
  const offline = new Error('offline')
  request.mockRejectedValue(offline)
  const launchId = 'a'.repeat(32)
  await expect(listIntegerInventory('41', { search:'', organization:'', kind:'' },
    {limit:50, signal:new AbortController().signal})).rejects.toBe(offline)
  await expect(getIntegerUnattendedStatus({siteId:'41', launchId})).rejects.toBe(offline)
  await expect(getImportedQuickPingHistory('41','2026-01-01','2026-01-02')).rejects.toBe(offline)
  const urls = request.mock.calls.map(([path]) => new URL(path,'http://localhost'))
  expect(urls).toHaveLength(3)
  for (const url of urls) {
    expect(decorators).toContain(url.pathname)
    expect(url.searchParams.get('site_id')).toBe('41')
  }
  expect(urls[0].searchParams.get('inventory')).toBe('true')
  expect(urls[1].searchParams.get('launch_id')).toBe(launchId)
})
