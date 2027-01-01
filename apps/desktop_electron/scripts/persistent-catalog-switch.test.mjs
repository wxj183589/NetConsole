import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { test } from 'node:test'
import { createCatalogChildShutdown } from './persistent-catalog-launch.mjs'
import { bindCatalogWindowTitle, catalogCollectorSourcePreparationMenu, catalogNativeLaunchPreparationMenu, catalogQuickPingPreparationMenu, catalogSiteMenu, catalogSyslogPreparationMenu, catalogStaticImportPreparationMenu, requestReturnFromStoppedCopy, requestReopenStoppedCatalog, runCatalogSiteWindows } from './persistent-catalog-switch.mjs'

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

test('native title shows verified selected site name despite legacy renderer title and refreshes a committed label', () => {
  const titles = []
  let onPageTitle,changed
  const window = {
    setTitle: title => titles.push(title),
    once:()=>undefined,
    on: (event, callback) => {
      assert.equal(event, 'page-title-updated')
      onPageTitle = callback
    },
  }
  const owner={siteId:a,siteChoices:[a,b],siteLabels:{[a]:'杭州9号线',[b]:'杭州10号线'},
    onSiteLabelsChanged:fn=>{changed=fn;return ()=>undefined}}
  bindCatalogWindowTitle(window,owner,'product')
  let prevented=false
  onPageTitle({preventDefault:()=>{prevented=true}},'NetConsole v1.5.29 by wxj')
  assert.equal(prevented,true)
  assert.deepEqual(titles,Array(2).fill('NetConsole V2 · 基础资料 · 杭州9号线'))
  owner.siteLabels={[a]:'杭州9号线维护',[b]:'杭州10号线'}
  changed()
  assert.equal(titles.at(-1),'NetConsole V2 · 基础资料 · 杭州9号线维护')
  bindCatalogWindowTitle(window,{siteId:b,siteChoices:[b]},'catalog')
  assert.equal(titles.at(-1),'NetConsole V2 · 只读目录 · 局点名称未核实')
})

test('site menu shows trusted names and retains opaque IDs only for switch routing', () => {
  const choices=[]
  const singleton=catalogSiteMenu({siteId:a,siteChoices:[a]},id=>choices.push(id))
  assert.equal(singleton.submenu[0].label,'当前局点：局点名称未核实')
  const menu=catalogSiteMenu({siteId:b,siteChoices:[a,b],siteLabels:{[a]:'杭州9号线',[b]:'杭州10号线'}},id=>choices.push(id))
  assert.equal(menu.submenu[0].label,'切换至：杭州9号线')
  menu.submenu[0].click()
  assert.equal(menu.submenu[1].label,'当前局点：杭州10号线')
  assert.equal(menu.submenu[1].enabled,false)
  assert.deepEqual(choices,[a])
  const duplicates=catalogSiteMenu({siteId:b,siteChoices:[a,b],siteLabels:{[a]:'局点',[b]:'局点'}},()=>{})
  assert.equal(duplicates.submenu[0].label,'切换至：局点（同名 1）')
  assert.equal(duplicates.submenu[1].label,'当前局点：局点（同名 2）')
})

test('Quick Ping native menu explains the independent operator path without authorizing', () => {
  const notices = []
  const menu = catalogQuickPingPreparationMenu(notice => notices.push(notice))
  assert.equal(menu.label, 'Quick Ping')
  assert.equal(notices.length, 0)
  menu.submenu[0].click()
  assert.equal(notices.length, 1)
  assert.match(notices[0].message, /独立批准.*不验证或授予权限/)
  assert.match(notices[0].detail, /关闭 V2 产品后/)
  assert.match(notices[0].detail, /--preview-intent.*--stage-intent/s)
  assert.match(notices[0].detail, /预览仅只读.*CONFIRM INTENT/s)
  assert.match(notices[0].detail, /不重复签发|不要重复签发/)
  assert.match(notices[0].detail, /--inspect-intent/)
  assert.match(notices[0].detail, /--verify-intent/)
  assert.match(notices[0].detail, /READY_FOR_EXPLICIT_PREPARE.*--confirm-prepare/s)
  assert.match(notices[0].detail, /--preview-completion.*--stage-completion.*STAGE COMPLETION/s)
})

test('packaged preparation notice prints the exact frozen interactive command, never invokes it', () => {
  const notices = []
  const menu = catalogQuickPingPreparationMenu(notice => notices.push(notice), true)
  menu.submenu[0].click()
  assert.equal(notices.length, 1)
  const detail = notices[0].detail
  assert.match(detail, /安装目录中的 Windows 本地交互控制台/)
  for (const mode of ['preview-intent', 'stage-intent', 'inspect-intent', 'verify-intent', 'confirm-prepare']) {
    assert.ok(detail.includes(`.\\resources\\backend\\NetConsoleBackend.exe --v2-quick-ping-prepare --${mode}`))
  }
  assert.match(detail, /键入 PREPARE/)
  for (const mode of ['preview-completion', 'stage-completion']) {
    assert.ok(detail.includes(`.\\resources\\backend\\NetConsoleBackend.exe --v2-quick-ping-completion-stage --${mode}`))
  }
  assert.doesNotMatch(detail, /python -m|--operator-directory|--allow-production-write/)
})

test('operator recheck holds presented owner and refuses switching before closure proof', async () => {
  const events = []
  let noticeReady
  const notice = new Promise(resolve => { noticeReady = resolve })
  let recheck
  const operator = new Promise(resolve => { recheck = resolve })
  let attempts = 0
  const run = runCatalogSiteWindows({
    isStopping: () => false,
    launch: async (site = a) => ({ siteId: site, siteChoices: [a, b], close: async () => {
      events.push(['close', site])
      if (site === a && ++attempts === 1) throw new Error('unconfirmed')
    } }),
    present: async owned => {
      events.push(['window', owned.siteId])
      return owned.siteId === a ? b : undefined
    },
    onCloseUnconfirmed: async () => { events.push(['notice']); noticeReady(); await operator },
  })
  await notice
  assert.deepEqual(events, [['window', a], ['close', a], ['notice']])
  recheck()
  await run
  assert.deepEqual(events, [['window', a], ['close', a], ['notice'], ['close', a], ['window', b], ['close', b]])
})

test('unpresented recovery candidate is held until process-exit proof, even on recovery failure', async () => {
  const events = []
  let count = 0
  const fail = () => {
    let attempts = 0
    return Object.assign(new Error('startup timeout'), { childClosed: false, retryClose: async () => {
      events.push(['check', count])
      if (++attempts === 1) throw new Error('not closed')
    } })
  }
  await assert.rejects(runCatalogSiteWindows({
    isStopping: () => false,
    launch: async (site = a) => {
      events.push(['launch', site])
      if (++count > 1) throw fail()
      return { siteId: site, siteChoices: [a, b], close: async () => { events.push(['close', site]) } }
    },
    present: async () => b,
    onCloseUnconfirmed: async () => { events.push(['notice', count]) },
  }), /startup timeout/)
  assert.deepEqual(events, [
    ['launch', a], ['close', a], ['launch', b], ['check', 2], ['notice', 2], ['check', 2],
    ['launch', a], ['check', 3], ['notice', 3], ['check', 3],
  ])
})

test('native-launch menu only instructs exact interactive identity preparation separately from grant', () => {
  for (const [packaged, command] of [
    [false, 'python -m netconsole.backend.v2_product_native_launch_prepare --confirm-prepare'],
    [true, '.\\resources\\backend\\NetConsoleBackend.exe --v2-native-launch-prepare --confirm-prepare'],
  ]) {
    const notices = []
    const menu = catalogNativeLaunchPreparationMenu(notice => notices.push(notice), packaged)
    assert.equal(menu.label, '原生启动')
    assert.equal(notices.length, 0)
    menu.submenu[0].click()
    assert.equal(notices.length, 1)
    assert.match(notices[0].message, /不签发任何采集授权.*不会执行命令或启动采集/)
    const detail = notices[0].detail
    assert.match(detail, /正常关闭 V2 产品并确认后端排空后/)
    assert.ok(detail.includes(command))
    assert.match(detail, /15 分钟.*键入 PREPARE/)
    assert.ok(detail.includes('--prepare-evidence'))
    assert.ok(detail.includes('--preview-run'))
    assert.ok(detail.includes('--confirm-run'))
    assert.match(detail, /APPROVE HEARTBEAT/)
    assert.match(detail, /独立操作员提供与该启动 ID 匹配的业务采集授权/)
    assert.match(detail, /不会覆盖或自动删除/)
    assert.doesNotMatch(detail, /--allow-production-write|--operator-directory|--start/)
  }
})

test('first collector source menu gives only exact explicit registration instructions', () => {
  for (const [packaged, command] of [
    [false, 'python -m netconsole.backend.v2_product_collector_source_prepare'],
    [true, '.\\resources\\backend\\NetConsoleBackend.exe --v2-collector-source-prepare'],
  ]) {
    const notices = []
    const menu = catalogCollectorSourcePreparationMenu(notice => notices.push(notice), packaged)
    assert.equal(menu.label, '采集源')
    assert.equal(notices.length, 0)
    menu.submenu[0].click()
    assert.equal(notices.length, 1)
    assert.match(notices[0].message, /尚无采集源和设备映射.*不登记采集源、不签发授权/)
    const detail = notices[0].detail
    assert.match(detail, /正常关闭 V2 产品并确认后端排空后/)
    assert.ok(detail.includes(`${command} --confirm-register --source-name "SOURCE_NAME" --device-id DEVICE_ID --local-device-id LOCAL_DEVICE_ID`))
    assert.match(detail, /大写占位符.*独立批准/)
    assert.match(detail, /明确键入 REGISTER.*不授予采集权限/)
    assert.doesNotMatch(detail, /--allow-production-write|--data-root|--operator-directory|--start/)
  }
})


test('Syslog menu instructs exact local prepare and closed-segment projection without execution', () => {
  const notices = []
  const menu = catalogSyslogPreparationMenu(notice => notices.push(notice), true)
  assert.equal(menu.label, 'Syslog')
  assert.equal(notices.length, 0)
  menu.submenu[0].click()
  assert.equal(notices.length, 1)
  assert.match(notices[0].message, /不执行命令、不自动授予权限、不启动采集/)
  assert.ok(notices[0].detail.includes('NetConsoleBackend.exe --v2-syslog-settings-prepare --confirm-save --address 0.0.0.0 --port 514 --tcp-enabled 1 --udp-enabled 1'))
  for (const mode of ['--prepare-evidence', '--preview-run', '--confirm-run']) {
    assert.ok(notices[0].detail.includes(`NetConsoleBackend.exe --v2-syslog-prepare ${mode}`))
  }
  for (const mode of ['--preview-projection CAPTURE_LAUNCH SEGMENT', '--prepare-projection CAPTURE_LAUNCH SEGMENT', '--confirm-projection']) {
    assert.ok(notices[0].detail.includes(`NetConsoleBackend.exe --v2-syslog-projection ${mode}`))
  }
  assert.doesNotMatch(notices[0].detail, /--allow-production-write|--operator-directory|--start/)
})

test('Static import menu gives only the exact native preparation command', () => {
  for (const [packaged, command] of [
    [false, 'python -m netconsole.backend.v2_static_catalog_import_prepare --confirm-prepare'],
    [true, '.\\resources\\backend\\NetConsoleBackend.exe --v2-static-import-prepare --confirm-prepare'],
  ]) {
    const notices = []
    const menu = catalogStaticImportPreparationMenu(notice => notices.push(notice), packaged)
    assert.equal(menu.label, 'Static 导入')
    menu.submenu[0].click()
    assert.equal(notices.length, 1)
    assert.match(notices[0].message, /不读取文件.*不创建授权.*不修改 DATA/)
    assert.ok(notices[0].detail.includes(command))
    assert.match(notices[0].detail, /完整文件名.*catalog-static-import approval.*SHA-256/s)
    assert.match(notices[0].detail, /CREATE_NEW.*不覆盖.*不改真实 DATA/s)
    assert.match(notices[0].detail, /键入 PREPARE/)
  }
})

test('native copy menu token opens only independently approved digest after prior clean close', async () => {
  const digest = 'a'.repeat(64)
  const choice = 'copy:' + digest
  const events = []
  await runCatalogSiteWindows({
    isStopping: () => false,
    launch: async request => {
      events.push(['launch', request])
      if (request === choice) return {siteId: a, siteChoices: [a], copyReadonly: true,
        close: async () => events.push(['close-copy'])}
      assert.equal(request, undefined)
      return {siteId: a, siteChoices: [a], copyReadonly: false, copyReaderScope: {digest, originBinding: "0".repeat(64)},
        close: async () => events.push(['close-source'])}
    },
    present: async owned => {
      events.push(['window', owned.copyReadonly])
      return owned.copyReadonly ? undefined : choice
    },
  })
  assert.deepEqual(events, [['launch', undefined], ['window', false], ['close-source'],
    ['launch', choice], ['window', true], ['close-copy']])
})

test('forged, missing or copy-origin copy selection never launches a second child', async () => {
  const digest = 'a'.repeat(64)
  for (const [owned, choice] of [
    [{copyReadonly: false, copyReaderScope: {digest, originBinding: "0".repeat(64)}}, 'copy:' + 'b'.repeat(64)],
    [{copyReadonly: false}, 'copy:' + digest],
    [{copyReadonly: true, copyReaderScope: {digest, originBinding: "0".repeat(64)}}, 'copy:' + digest],
    [{copyReadonly: false, copyReaderScope: {digest: 'bad'}}, 'copy:bad'],
  ]) {
    let launches = 0
    await assert.rejects(runCatalogSiteWindows({
      isStopping: () => false,
      launch: async () => {
        launches++
        return {siteId: a, siteChoices: [a, choice], ...owned, close: async () => {}}
      },
      present: async () => choice,
    }), /Unapproved/)
    assert.equal(launches, 1)
  }
})

test('failed independently approved copy launch can restore source only after exact candidate exit', async () => {
  const digest = 'a'.repeat(64)
  const events = []
  let count = 0
  await runCatalogSiteWindows({
    isStopping: () => false,
    launch: async request => {
      events.push(['launch', request])
      if (++count === 2) throw Object.assign(new Error('copy failed'), {childClosed: false,
        retryClose: async () => events.push(['observed candidate exit'])})
      return {siteId: a, siteChoices: [a], copyReadonly: false, copyReaderScope: {digest, originBinding: "0".repeat(64)},
        close: async () => events.push(['closed source'])}
    },
    present: async () => count === 1 ? 'copy:' + digest : undefined,
    onCloseUnconfirmed: async () => assert.fail('candidate exact exit observed'),
  })
  assert.deepEqual(events, [['launch', undefined], ['closed source'], ['launch', 'copy:' + digest],
    ['observed candidate exit'], ['launch', a], ['closed source']])
})

test('confirmed local child exit without clean proof prevents reopen and reports once', async () => {
  const { spawn } = await import('node:child_process')
  const { once } = await import('node:events')
  const { createCatalogChildShutdown } = await import('./persistent-catalog-launch.mjs')
  for (const code of [0, 17]) {
    const child = spawn(process.execPath, ['-e', 'process.exit(Number(process.argv[1]))', String(code)],
      { stdio: ['pipe', 'ignore', 'ignore'], windowsHide: true })
    const shutdown = createCatalogChildShutdown(child, { confirmedClosed: () => false })
    const exited = once(child, 'exit')
    const notices = []
    let launches = 0, closeAttempts = 0
    await assert.rejects(runCatalogSiteWindows({
      isStopping: () => false,
      launch: async () => {
        assert.equal(++launches, 1, 'no replacement child may launch without clean proof')
        return { siteId: a, siteChoices: [a, b], copyReadonly: false, close: async () => {
          // Bound the regression on older versions that would poll forever.
          if (++closeAttempts === 1) await shutdown.close()
        } }
      },
      present: async () => {
        assert.deepEqual(await exited, [code, null])
        return b
      },
      onCloseUnconfirmed: async context => notices.push(context),
    }), error => error.childExited === true && /close unconfirmed/.test(error.message))
    assert.equal(launches, 1)
    assert.equal(closeAttempts, 1)
    assert.deepEqual(notices, [{ copyReadonly: false, terminal: true }])
  }
})

test('read-only copy timeout allows observation, terminal abnormal exit does not reopen source', async () => {
  for (const terminal of [false, true]) {
    const notices = []
    let attempts = 0, launches = 0
    const run = runCatalogSiteWindows({
      isStopping: () => false,
      launch: async () => {
        launches++
        return {siteId: a, siteChoices: [a], copyReadonly: true, close: async () => {
          attempts++
          if (attempts === 1 || terminal) throw Object.assign(new Error('close unconfirmed'), {
            childExited: terminal,
          })
        }}
      },
      present: async () => undefined,
      onCloseUnconfirmed: async context => notices.push(context),
    })
    if (terminal) await assert.rejects(run, /close unconfirmed/)
    else await run
    assert.equal(launches, 1)
    assert.equal(attempts, terminal ? 1 : 2)
    assert.deepEqual(notices, [{copyReadonly: true, terminal}])
  }
})

test('native return menu action requires an owned copy, prior source context, current window and explicit confirmation', async () => {
  let current = true, confirmed = 0
  const options = { owned: {copyReadonly: true}, canReturnToSource: true,
    isCurrent: () => current, confirm: async () => { confirmed++; return true } }
  assert.equal(await requestReturnFromStoppedCopy({...options, owned: {copyReadonly: false}}), undefined)
  assert.equal(await requestReturnFromStoppedCopy({...options, canReturnToSource: false}), undefined)
  current = false
  assert.equal(await requestReturnFromStoppedCopy(options), undefined)
  assert.equal(confirmed, 0)
  current = true
  assert.equal(await requestReturnFromStoppedCopy({...options, confirm: async () => false}), undefined)
  assert.equal(await requestReturnFromStoppedCopy({...options, confirm: async () => { current = false; return true }}), undefined)
  current = true
  assert.equal(await requestReturnFromStoppedCopy(options), 'return-to-source')
  assert.equal(confirmed, 1)
})

test('return from a copy uses only its actually preceding local site, never the copied site ID', async () => {
  const digest = 'c'.repeat(64)
  const copy = 'copy:' + digest
  const events = []
  let launches = 0
  await runCatalogSiteWindows({
    isStopping: () => false,
    launch: async (request, context) => {
      events.push(['launch', request])
      launches++
      if (request === a) assert.deepEqual(context, {returnOriginBinding: '0'.repeat(64)})
      else assert.equal(context, undefined)
      if (request === copy) return {siteId: b, siteChoices: [b], copyReadonly: true,
        close: async () => events.push(['close-copy', b])}
      assert.ok(request === undefined || request === a)
      return {siteId: a, siteChoices: [a], copyReadonly: false, copyReaderScope: {digest, originBinding: "0".repeat(64)},
        close: async () => events.push(['close-source', a])}
    },
    present: async (owned, context) => {
      events.push(['window', owned.siteId, context?.canReturnToSource === true])
      if (owned.copyReadonly) return 'return-to-source'
      return launches === 1 ? copy : undefined
    },
  })
  assert.deepEqual(events, [['launch', undefined], ['window', a, false], ['close-source', a],
    ['launch', copy], ['window', b, true], ['close-copy', b],
    ['launch', a], ['window', a, false], ['close-source', a]])
})

test('direct copy or ordinary window cannot fabricate return authority without preceding local copy selection', async () => {
  for (const copyReadonly of [true, false]) {
    let launches = 0
    await assert.rejects(runCatalogSiteWindows({
      isStopping: () => false,
      launch: async () => { launches++; return {siteId: a, siteChoices: [a], copyReadonly, close: async () => {}} },
      present: async (_owned, context) => {
        assert.equal(context, undefined)
        return 'return-to-source'
      },
    }), /Unapproved/)
    assert.equal(launches, 1)
  }
})

test('copy return never launches source after terminal abnormal close; plain copy window exit also does not reopen', async () => {
  for (const abnormal of [false, true]) {
    let launches = 0
    const notices = []
    const digest = 'e'.repeat(64)
    const run = runCatalogSiteWindows({
      isStopping: () => false,
      launch: async () => {
        launches++
        return launches === 1 ? {siteId: a, siteChoices: [a], copyReadonly: false,
          copyReaderScope: {digest, originBinding: "0".repeat(64)}, close: async () => {}}
          : {siteId: b, siteChoices: [b], copyReadonly: true, close: async () => {
            if (abnormal) throw Object.assign(new Error('close unconfirmed'), {childExited: true})
          }}
      },
      present: async owned => owned.copyReadonly ? (abnormal ? 'return-to-source' : undefined) : 'copy:' + digest,
      onCloseUnconfirmed: async context => notices.push(context),
    })
    if (abnormal) await assert.rejects(run, /close unconfirmed/)
    else await run
    assert.equal(launches, 2)
    assert.deepEqual(notices, abnormal ? [{copyReadonly: true, terminal: true}] : [])
  }
})

test('failed source reopening after clean return retires candidate but never silently reopens copied site', async () => {
  const digest = 'f'.repeat(64)
  const events = []
  let launches = 0
  await assert.rejects(runCatalogSiteWindows({
    isStopping: () => false,
    launch: async request => {
      events.push(['launch', request])
      if (++launches === 3) throw Object.assign(new Error('source approval unavailable'), {childClosed: false,
        retryClose: async () => events.push(['retired failed source candidate'])})
      return launches === 1 ? {siteId: a, siteChoices: [a], copyReadonly: false,
        copyReaderScope: {digest, originBinding: "0".repeat(64)}, close: async () => events.push(['closed source'])}
        : {siteId: b, siteChoices: [b], copyReadonly: true, close: async () => events.push(['closed copy'])}
    },
    present: async owned => owned.copyReadonly ? 'return-to-source' : 'copy:' + digest,
    onCloseUnconfirmed: async () => assert.fail('candidate exact exit observed'),
    onReturnUnavailable: async () => events.push(['return failed notice']),
  }), /source approval unavailable/)
  assert.deepEqual(events, [['launch', undefined], ['closed source'], ['launch', 'copy:' + digest],
    ['closed copy'], ['launch', a], ['retired failed source candidate'], ['return failed notice']])
})

test('confirmed configuration maintenance reopens exact same site and checks actual native capability',async()=>{
  const launches=[],closed=[]
  let presented=0
  await runCatalogSiteWindows({
    launch:async(request)=>{
      launches.push(request)
      return {siteId:'8',siteChoices:['8','9'],copyReadonly:false,configSchemaUpgradeConfirmed:launches.length===1,
        runtimeCollectionOperations:launches.length===2?['config-snapshot']:[],close:async()=>closed.push(launches.length)}
    },
    present:async()=>++presented===1?'restart-config-schema':undefined,isStopping:()=>false,
  })
  assert.deepEqual(launches,[undefined,'8'])
  assert.deepEqual(closed,[1,2])
  assert.equal(presented,2)
  await assert.rejects(runCatalogSiteWindows({
    launch:async()=>({siteId:'8',siteChoices:['8'],copyReadonly:false,configSchemaUpgradeConfirmed:false,close:async()=>{}}),
    present:async()=>'restart-config-schema',isStopping:()=>false,
  }),/Unconfirmed/)
})

test('an interrupted writer without a stable successor reopens its own site only once', async () => {
  const order = []
  let launches = 0
  await assert.rejects(runCatalogSiteWindows({
    isStopping: () => false,
    launch: async request => {
      const current = ++launches
      order.push(['launch', request])
      return { siteId: a, siteChoices: [a, b], copyReadonly: false, launchId: `launch-${current}`,
        token: `token-${current}`, interruptedWriterExited: () => true, close: async () => {
          order.push(['exit', current])
          throw Object.assign(new Error('exit without close proof'), { childExited: true })
        } }
    },
    present: async () => 'recover-interrupted-site',
    onCloseUnconfirmed: async context => order.push(['terminal', context.terminal]),
  }), /exit without close proof/)
  assert.deepEqual(order, [['launch', undefined], ['exit', 1], ['launch', a], ['exit', 2], ['terminal', true]])
})

test('a stable writable successor restores one retry for the next independent exit', async () => {
  const requests = []
  const stoppedObservations = []
  let confirmStability
  await runCatalogSiteWindows({
    isStopping: () => false,
    launch: async requestedSite => {
      requests.push(requestedSite)
      const current = requests.length
      return { siteId: a, siteChoices: [a], copyReadonly: false, launchId: `launch-${current}`,
        token: `token-${current}`, interruptedWriterExited: () => current < 3,
        observeStablePrimaryWriter: onStable => {
          confirmStability = onStable
          return () => stoppedObservations.push(current)
        }, close: async () => {
          if (current < 3) throw Object.assign(new Error('unexpected exit'), { childExited: true })
        } }
    },
    present: async () => {
      if (requests.length === 2) confirmStability()
      return requests.length < 3 ? 'recover-interrupted-site' : undefined
    },
  })
  assert.deepEqual(requests, [undefined, a, a])
  assert.deepEqual(stoppedObservations, [2, 3])
})

test('an interrupted restart requires trusted writer exit and waits for the native child close observation', async () => {
  for (const [copyReadonly, writerExited, childExited, switchInProgress] of [
    [true, true, true, false], [false, false, true, false],
    [false, true, false, false], [false, true, true, true],
  ]) {
    let launches = 0
    await assert.rejects(runCatalogSiteWindows({
      isStopping: () => false,
      launch: async () => {
        ++launches
        return { siteId: a, siteChoices: [a, b], copyReadonly, launchId: 'original', token: 'token',
          interruptedWriterExited: () => writerExited, close: async () => {
            throw Object.assign(new Error('native close unconfirmed'), { childExited })
          } }
      },
      present: async () => switchInProgress ? b : 'recover-interrupted-site',
    }), /native close unconfirmed/)
    assert.equal(launches, 1)
  }
})


for (const reuseToken of [false,true]) test('confirmed stopped native site '+(reuseToken?'rejects reused token':'reopens only after actual owned close, fresh tokens and cold SQLite data'), async () => {
  const {spawn}=await import('node:child_process')
  const {createInterface}=await import('node:readline')
  const {once}=await import('node:events')
  const {mkdtemp,rm}=await import('node:fs/promises')
  const {tmpdir}=await import('node:os')
  const {join}=await import('node:path')
  const directory=await mkdtemp(join(tmpdir(),'nc-stopped-reopen-'))
  const file=join(directory,'Static.db')
  let live,launchCount=0,closeAttempts=0,confirmCount=0
  const children=new Set()
  const notices=[]
  const events=[]
  const ownerNames=['quick_ping','heartbeat','syslog','fit_ap_optical','switch_lldp','switch_port_inventory','ac_fit_ap_resources','mr_mesh_link','ac_mesh_link','config_snapshot','device_diagnostic']
  try {
    const run=runCatalogSiteWindows({
      isStopping:()=>false,
      launch:async (siteId=a)=>{
        assert.equal(live,undefined)
        assert.equal(siteId,a)
        const index=++launchCount
        const token=String(reuseToken?1:index).repeat(32),launchId=String(index+4).repeat(32)
        const script=`
          import {DatabaseSync} from 'node:sqlite'
          import {createServer} from 'node:http'
          import {createInterface} from 'node:readline'
          const [file,token,launchId,siteId,index,ownerJson]=process.argv.slice(1)
          const db=new DatabaseSync(file)
          if(index==='1')db.exec("CREATE TABLE device(id INTEGER PRIMARY KEY,name TEXT); INSERT INTO device VALUES(41,'confirmed');")
          let phase='DRAIN_PENDING'
          const owners=JSON.parse(ownerJson)
          const server=createServer((req,res)=>{
            const url=new URL(req.url,'http://127.0.0.1')
            if(req.headers['x-netconsole-session']!==token || url.pathname!=='/api/v2/integer/unattended/status'
              || url.searchParams.get('site_id')!==siteId || url.searchParams.get('launch_id')!==launchId){
              res.writeHead(403);res.end();return
            }
            res.setHeader('content-type','application/json')
            res.end(JSON.stringify({model:'netconsole-v2-integer',schema_version:1,site_id:siteId,launch_id:launchId,
              state:phase,terminal_for_launch:true,aggregate_start_available:false,aggregate_request_pending:false,
              owners:Object.fromEntries(owners.map(name=>[name,{configured:true,drain:phase==='DRAINED'?'DRAINED':'UNCONFIRMED'}]))}))
          })
          server.listen(0,'127.0.0.1',()=>console.log(JSON.stringify({port:server.address().port,row:db.prepare('SELECT id,name FROM device').get()})))
          const input=createInterface({input:process.stdin})
          input.on('line',line=>{
            if(line==='drained'){phase='DRAINED';console.log('drained')}
            if(line==='close'){input.close();db.close();server.close(()=>process.exit(0))}
          })
        `
        const child=spawn(process.execPath,['--input-type=module','-e',script,file,token,launchId,siteId,String(index),JSON.stringify(ownerNames)],{stdio:['pipe','pipe','pipe']})
        children.add(child)
        child.stderr.resume()
        const exited=once(child,'exit')
        const output=createInterface({input:child.stdout})
        const [ready]=await once(output,'line')
        const actual=JSON.parse(ready)
        assert.deepEqual(actual.row,{id:41,name:'confirmed'})
        live={siteId,siteChoices:[a],copyReadonly:false,baseUrl:'http://127.0.0.1:'+actual.port,token,launchId,
          markDrained:async()=>{
            const ack=once(output,'line')
            child.stdin.write('drained\n')
            assert.deepEqual(await ack,['drained'])
          },
          close:async()=>{
            events.push(['close',index])
            if(index===1 && ++closeAttempts===1)throw new Error('native process exit pending')
            child.stdin.write('close\n')
            assert.deepEqual(await exited,[0,null])
            children.delete(child)
            output.close()
            live=undefined
          }}
        events.push(['launch',index,siteId,token,launchId])
        return live
      },
      present:async owned=>{
        if(launchCount!==1){assert.equal(reuseToken,false);return undefined}
        const ask=()=>requestReopenStoppedCatalog({owned,isCurrent:()=>true,confirm:async()=>{confirmCount++;return true}})
        assert.equal(await ask(),undefined)
        assert.equal(confirmCount,0)
        await owned.markDrained()
        assert.equal(await requestReopenStoppedCatalog({owned,isCurrent:()=>true,confirm:async()=>false}),undefined)
        return ask()
      },
      onCloseUnconfirmed:async ()=>{
        notices.push('pending')
        assert.equal(launchCount,1)
        assert.ok(live)
      },
    })
    if(reuseToken)await assert.rejects(run,/Fresh same-site owned launch unconfirmed/)
    else await run
    assert.equal(launchCount,2)
    assert.equal(confirmCount,1)
    assert.deepEqual(notices,['pending'])
    if(reuseToken)assert.equal(events[0][3],events[3][3])
    else assert.notEqual(events[0][3],events[3][3])
    assert.notEqual(events[0][4],events[3][4])
    assert.deepEqual(events.map(event=>event.slice(0,2)),[['launch',1],['close',1],['close',1],['launch',2],['close',2]])
  } finally {for(const child of children){child.kill();await once(child,'exit')} await rm(directory,{recursive:true,force:true})}
})

test('unapproved reopen sentinel never produces a new presented site',async()=>{
  const forged=scenario(['reopen-current-site'])
  await assert.rejects(forged.run,/Unapproved Catalog reopen/)
  assert.deepEqual(forged.events,[['launch',a],['window',a],['close',a]])
  const choices=[]
  const local={siteId:a,siteChoices:[a],copyReadonly:false}
  catalogSiteMenu(local,()=>{},()=>choices.push('reopen')).submenu.at(-1).click()
  assert.deepEqual(choices,['reopen'])
  assert.equal(catalogSiteMenu({...local,copyReadonly:true},()=>{},()=>{}).submenu.length,1)
})

for (const proofArrival of ['at-first-notice', 'after-recheck', 'missing-frame']) {
  test(`failed shutdown notice checks only original child: ${proofArrival}`, async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const child = new EventEmitter()
    const commands = []
    let closedFrame = false
    let notices = 0
    let checks = 0
    let nextNotice
    let state = 'pending'
    child.stdin = { end: command => commands.push(JSON.parse(command)) }
    child.kill = () => assert.fail('must never kill the original child')
    const shutdown = createCatalogChildShutdown(child, {
      confirmedClosed: () => closedFrame,
      timeoutMs: 10,
    })
    const firstNotice = new Promise(resolve => { nextNotice = resolve })
    const run = runCatalogSiteWindows({
      launch: async () => ({ siteId: a, close: () => { checks += 1; return shutdown.close() } }),
      present: async () => undefined,
      isStopping: () => false,
      onCloseUnconfirmed: async context => {
        if (context?.terminal) return
        notices += 1
        if (proofArrival === 'at-first-notice') {
          closedFrame = true
          child.emit('close', 0, null)
        }
        nextNotice()
        throw new Error('fixture Electron notice rejected')
      },
    })
    const observed = run.then(() => { state = 'closed' }, () => { state = 'failed' })
    try {
      await Promise.resolve()
      await Promise.resolve()
      assert.equal(checks, 1)
      t.mock.timers.tick(10)
      await firstNotice
      await Promise.resolve() // the rejected notice has entered backoff
      t.mock.timers.tick(249)
      assert.equal(checks, 1)
      assert.equal(state, 'pending')
      t.mock.timers.tick(1)
      assert.equal(checks, 1) // timer resolves, but retry starts in a microtask
      await Promise.resolve()
      assert.equal(checks, 2, 'rejection must allow a bounded recheck')
      if (proofArrival !== 'at-first-notice') {
        const secondNotice = new Promise(resolve => { nextNotice = resolve })
        t.mock.timers.tick(10)
        await secondNotice
        await Promise.resolve()
        assert.equal(notices, 2)
        assert.equal(state, 'pending')
        if (proofArrival === 'after-recheck') closedFrame = true
        child.emit('close', 0, null)
        t.mock.timers.tick(250)
      }
      await observed
      assert.equal(state, proofArrival === 'missing-frame' ? 'failed' : 'closed')
      assert.deepEqual(commands, [{ command: 'shutdown' }])
    } finally {
      t.mock.timers.reset()
    }
  })
}
