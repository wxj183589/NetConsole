import { expect, test, type Page } from '@playwright/test'
import { resolve } from 'node:path'

const evidence = process.env.NETCONSOLE_UI0_EVIDENCE
if (!evidence) throw new Error('Load the UI-0 Playwright configuration to select an evidence directory')
const modules = [['组织结构','01-organization'],['AC 管理','02-ac'],['MESH 分析','03-mesh'],['任务中心','04-tasks']] as const

async function openModule(page: Page, name: string) {
  await page.getByRole('complementary', { name:'全局导航' }).getByRole('button', { name,exact:true }).click()
  await expect(page.getByRole('heading', { level:1,name })).toBeVisible()
}

function moduleNav(page: Page, name: string) {
  return page.getByRole('navigation', { name:'模块功能' }).getByRole('button', { name,exact:true })
}

test('four pages render with bounded panes and isolated requests', async ({ page }, info) => {
  const unexpected: string[] = []
  const errors: string[] = []
  page.on('request', request => {
    const url = new URL(request.url())
    if (url.origin !== 'http://127.0.0.1:4180' || /^\/(api|ws)(\/|$)/.test(url.pathname)) unexpected.push(request.url())
  })
  page.on('websocket', connection => unexpected.push(connection.url()))
  page.on('pageerror', error => errors.push(error.message))
  await page.goto('/')
  for (const [name, file] of modules) {
    await openModule(page, name)
    if (name === 'MESH 分析') await expect(page.locator('figure canvas')).toHaveCount(6)
    await page.evaluate(() => document.fonts.ready)
    const bounds = await page.evaluate(() => {
      const main = [...document.querySelectorAll('main')].find(el => el.getClientRects().length)!
      const context = main.nextElementSibling as HTMLElement
      const viewWidth = document.documentElement.clientWidth
      return {
        viewportOverflow: document.documentElement.scrollWidth > viewWidth,
        panesOverlap: main.getBoundingClientRect().right > context.getBoundingClientRect().left,
        clipped: [main, context, ...main.querySelectorAll<HTMLElement>('.table-scroll, .surface, .metric')]
          .some(el => el.scrollWidth > el.clientWidth + 1),
        verticalOverflow: main.scrollHeight > main.clientHeight + 1,
        contextWidth: context.getBoundingClientRect().width,
      }
    })
    expect(bounds).toEqual({ viewportOverflow:false, panesOverlap:false, clipped:false, verticalOverflow:false, contextWidth:344 })
    await page.screenshot({ path:resolve(evidence, 'screenshots', info.project.name, file + '.png'), animations:'disabled' })
  }
  expect(unexpected).toEqual([])
  expect(errors).toEqual([])
})

test('shell toggles and tabs keep module context', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name:'折叠全局导航' }).click()
  await expect(page.getByRole('complementary', { name:'全局导航' })).toBeHidden()
  await page.getByRole('button', { name:'展开全局导航' }).click()
  await page.getByRole('button', { name:'收缩功能导航' }).click()
  await expect(moduleNav(page,'组织目录')).toBeVisible()
  await page.getByRole('button', { name:'展开功能导航' }).click()
  await page.getByRole('button', { name:'隐藏功能导航' }).click()
  await expect(page.getByRole('navigation', { name:'模块功能' })).toBeHidden()
  await page.getByRole('button', { name:'显示功能导航' }).click()
  await page.getByRole('button', { name:'收缩上下文' }).click()
  await expect(page.getByRole('heading', { name:'云桥站' })).toBeHidden()
  await page.getByRole('button', { name:'展开上下文' }).click()
  await page.getByRole('button', { name:'关闭上下文' }).click()
  await openModule(page, 'AC 管理')
  await expect(page.getByRole('complementary', { name:'AP 详情' })).toBeVisible()
  const tabs = page.getByRole('navigation', { name:'工作区标签' })
  await tabs.getByRole('button', { name:'组织结构',exact:true }).click()
  await expect(page.getByRole('complementary', { name:'节点详情' })).toBeHidden()
  await page.getByRole('button', { name:'上下文',exact:true }).click()
  await expect(page.getByRole('complementary', { name:'节点详情' })).toBeVisible()
  await tabs.getByRole('button', { name:'关闭标签 AC 管理' }).click()
  await expect(tabs.getByRole('button', { name:'AC 管理',exact:true })).toBeHidden()
})

test('organization edits in memory and navigates device association', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name:'全部收缩' }).click()
  await expect(page.getByRole('main').getByRole('button', { name:'云桥站',exact:true })).toBeHidden()
  await page.getByRole('button', { name:'全部展开' }).click()
  await page.getByRole('button', { name:'编辑节点' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('名称', { exact:true }).fill('云桥站 · 验收')
  await dialog.getByLabel('建设阶段').selectOption('联调')
  await dialog.getByLabel('参与收集').uncheck()
  await dialog.getByRole('button', { name:'保存模拟修改' }).click()
  const panel = page.getByRole('complementary', { name:'节点详情' })
  await expect(panel.getByRole('heading', { name:'云桥站 · 验收' })).toBeVisible()
  await expect(panel.getByText('云桥站 / 工程站 S01')).toBeVisible()
  await expect(panel.getByText('未参与')).toBeVisible()
  await panel.getByRole('button', { name:/AP-YQ-01/ }).click()
  await panel.getByRole('button', { name:'在 AC 管理查看' }).click()
  await expect(page.getByRole('complementary', { name:'AP 详情' }).getByRole('heading', { name:'AP-YQ-01' })).toBeVisible()
})

test('AC resource navigation filters and handles an empty controller', async ({ page }) => {
  await page.goto('/')
  await openModule(page,'AC 管理')
  await page.getByLabel('无线状态过滤').selectOption('OFFLINE')
  await expect(page.getByRole('main').getByRole('button', { name:'AP-XG-08' })).toBeVisible()
  await expect(page.getByRole('main').getByRole('button', { name:'AP-YQ-01' })).toBeHidden()
  await moduleNav(page,'AP 组').click()
  await page.getByRole('button', { name:'MAINLINE-5G',exact:true }).click()
  await expect(page.getByLabel('搜索 AP')).toHaveValue('MAINLINE-5G')
  await moduleNav(page,'LLDP 邻居').click()
  await expect(page.getByText('GE1/0/1', { exact:true })).toBeVisible()
  await moduleNav(page,'AC 列表').click()
  await page.getByRole('button', { name:'AC-02',exact:true }).click()
  await expect(page.getByRole('complementary', { name:'AC 详情' }).getByText('192.0.2.11')).toBeVisible()
  await moduleNav(page,'FIT-AP 资源').click()
  await expect(page.getByText('没有匹配记录')).toBeVisible()
})

test('MESH controls synchronise samples and chart panels', async ({ page }) => {
  await page.goto('/')
  await openModule(page,'MESH 分析')
  await page.getByLabel('区间', { exact:true }).selectOption('1')
  await page.getByLabel('AP', { exact:true }).selectOption('AP-SY-01')
  await page.getByLabel('列车', { exact:true }).selectOption('0702')
  await page.getByLabel('时间范围', { exact:true }).selectOption('5')
  const time = page.getByRole('slider', { name:'采样时间' })
  await time.press('Home')
  const panel = page.getByRole('complementary', { name:'链路上下文' })
  await expect(panel.getByText('0702 编组 · 09:40 UTC+08:00')).toBeVisible()
  await expect(panel.getByText('AP-XG-08', { exact:true })).toBeVisible()
  await moduleNav(page,'样本明细').click()
  await page.getByRole('button', { name:'09:42',exact:true }).click()
  await expect(panel.getByText('0702 编组 · 09:42 UTC+08:00')).toBeVisible()
  await moduleNav(page,'指标说明').click()
  await expect(page.getByText('采样窗口内重传帧占比。')).toBeVisible()
})

test('task queue supports all types, custom parameters and review tabs', async ({ page }) => {
  await page.goto('/')
  await openModule(page,'任务中心')
  const panel = page.getByRole('complementary', { name:'任务详情' })
  await page.getByRole('button', { name:'JOB-1047' }).click()
  await panel.getByRole('button', { name:'结果文件' }).click()
  await expect(panel.getByText('JOB-1047-summary.json')).toBeVisible()
  await panel.getByRole('button', { name:'审计',exact:true }).click()
  await expect(panel.getByText('AUD-JOB-1047')).toBeVisible()
  await page.getByRole('button', { name:'新建模拟任务' }).click()
  const dialog = page.getByRole('dialog')
  const type = dialog.getByLabel('任务类型')
  await expect(type.locator('option')).toHaveText(['配置收集','诊断收集','下发配置','光衰收集','LLDP 收集','自定义命令参数收集'])
  await type.selectOption('自定义命令参数收集')
  await dialog.getByLabel('模拟参数').fill('DEMO-PRESET')
  await dialog.getByRole('button', { name:'加入模拟队列' }).click()
  await expect(panel.getByText('DEMO-PRESET')).toBeVisible()
  await panel.getByRole('button', { name:'任务日志' }).click()
  await expect(panel.getByText(/JOB-1049 进入模拟队列/)).toBeVisible()
  await page.getByRole('button', { name:'2 排队中' }).click()
  await expect(page.getByRole('main').getByRole('button', { name:'JOB-1048' })).toBeHidden()
  await expect(page.getByRole('main').getByRole('button', { name:'JOB-1049' })).toBeVisible()
})
