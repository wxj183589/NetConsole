import { describe, expect, it, vi } from 'vitest'
import { assertFitApResourceCurrent, fitApResourceCurrentPath, getFitApAcWebTarget, getFitApResourceDetail, getFitApUnauthenticatedCurrent } from './v2FitApResources'

const request=vi.hoisted(()=>vi.fn())
vi.mock('./client',()=>({apiRequest:request}))

const scope = { siteId: '41', launchId: 'a'.repeat(32), acId: '43', addressId: '44' }

it.each([['192.0.2.44', '192.0.2.44'], ['2001:db8::44', '[2001:db8::44]']])(
  'accepts HTTPS 443 only for the authenticated AC address %s', async (address, host) => {
    const selected = { ...scope, role: 'BACKUP' as const, address }
    const wire = { site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44, role: 'BACKUP', address, url: 'https://' + host + ':443' }
    request.mockReset().mockResolvedValueOnce(wire)
    expect(await getFitApAcWebTarget(selected)).toBe(wire.url)
    expect(request.mock.calls[0][0]).toBe('/api/v2/integer/catalog/ac-web-target?site_id=41&requested_launch_id=' + scope.launchId + '&ac_id=43&address_id=44')
    for (const invalid of [{ role: 'PRIMARY' }, { address_id: 45 }, { launch_id: 'b'.repeat(32) }, { site_id: 42 },
      { url: 'https://' + host + ':8443' }, { url: wire.url + '/path' }, { url: 'http://' + host + ':443' },
      { url: 'https://user@192.0.2.44:443' }, { url: 'https://192.0.2.99:443' }]) {
      request.mockResolvedValueOnce({ ...wire, ...invalid })
      await expect(getFitApAcWebTarget(selected)).rejects.toThrow('AC Web 目标范围无效')
    }
  },
)

describe('v2 AC FIT-AP resources', () => {
  it('builds an exact integer read path', () => {
    expect(fitApResourceCurrentPath(scope)).toBe(
      '/api/v2/integer/catalog/ac-fit-ap-resources?site_id=41&requested_launch_id=' + 'a'.repeat(32) + '&ac_id=43&address_id=44&limit=1000',
    )
    expect(fitApResourceCurrentPath(scope, undefined, { groupName: 'Line A / East' })).toContain('&group_name=Line+A+%2F+East')
    expect(fitApResourceCurrentPath(scope, 'c'.repeat(64) + ':1', { groupName: 'Line A' }, 'AP-01'))
      .toContain('&cursor=' + encodeURIComponent('c'.repeat(64) + ':1') + '&group_name=Line+A&search=AP-01')
    expect(fitApResourceCurrentPath(scope, undefined, undefined, '  192.0.2.1  ')).toContain('&search=192.0.2.1')
    expect(fitApResourceCurrentPath(scope, undefined, { ungrouped: true })).toContain('&ungrouped=true')
    expect(() => fitApResourceCurrentPath(scope, undefined, { groupName: ' ', ungrouped: true })).toThrow()
  })

  it('accepts an observed snapshot and rejects invented absent metadata', () => {
    expect(() => assertFitApResourceCurrent(scope, {
      site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44,
      status: 'observed', source_id: '45', generation_id: '46', observed_at_ns: '47', evidence: 'b'.repeat(64),
      items: [{ ap_name: 'AP-01' }], group_names: ['default'], total_count: 1, filtered_total_count: 1,
      reported_states:{running:0,offline:0,other_known:0,unknown:1}, next_cursor: null,
    })).not.toThrow()
    expect(() => assertFitApResourceCurrent(scope, {
      site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44,
      status: 'absent', source_id: '45', generation_id: null, observed_at_ns: null, evidence: null, items: [], group_names: [], total_count: 0, filtered_total_count: 0, reported_states:null, next_cursor: null,
    })).toThrow()
  })

  it('binds native FIT-AP detail to integer ownership and the exact AC observation', async () => {
    const current = {
      site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44, status: 'observed' as const,
      source_id: '45', generation_id: '46', observed_at_ns: '47', evidence: 'b'.repeat(64),
      items: [], group_names: [], total_count: 0, filtered_total_count: 0,
      reported_states: { running: 0, offline: 0, other_known: 0, unknown: 0 }, next_cursor: null,
    }
    const detailScope = { ...scope, fitApId: '48' }
    const detail = {
      site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44, fit_ap_id: 48,
      ac_name: 'AC-01', ap_name: 'AP-01', status: 'observed' as const, reason: null,
      source_id: 45, generation_id: 46, observed_at_ns: '47', evidence: 'b'.repeat(64),
      resource: { ap_name: 'AP-01', state_raw: 'R/M' },
    }
    request.mockReset().mockResolvedValueOnce(detail)
    expect(await getFitApResourceDetail(detailScope, current)).toEqual(detail)
    expect(request.mock.calls[0][0]).toContain('fit_ap_id=48&source_id=45&generation_id=46&observed_at_ns=47')
    request.mockResolvedValueOnce({ ...detail, address_id: 49 })
    await expect(getFitApResourceDetail(detailScope, current)).rejects.toThrow('V2 FIT-AP 详情范围无效')
    for (const changed of [{ site_id: 42 }, { launch_id: 'b'.repeat(32) }, { ac_id: 49 }, { address_id: 49 }]) {
      request.mockReset().mockResolvedValue(detail)
      await expect(getFitApResourceDetail(detailScope, { ...current, ...changed })).rejects.toThrow()
      expect(request).not.toHaveBeenCalled()
    }
    for (const changed of [{ source_id: 49 }, { generation_id: 49 }, { observed_at_ns: '49' }, { evidence: 'c'.repeat(64) }]) {
      for (const state of [detail, { ...detail, status: 'unknown' as const, reason: 'not_in_observation', resource: null }]) {
        request.mockReset().mockResolvedValueOnce({ ...state, ...changed })
        await expect(getFitApResourceDetail(detailScope, current)).rejects.toThrow('V2 FIT-AP 详情范围无效')
      }
    }
    request.mockReset().mockResolvedValueOnce({ ...detail, status: 'unknown', reason: 'not_in_observation', resource: null })
    expect(await getFitApResourceDetail(detailScope, current)).toMatchObject({ status: 'unknown', resource: null })
    request.mockReset().mockResolvedValueOnce({ ...detail, status: 'unknown', reason: 'current_absent',
      source_id: null, generation_id: null, observed_at_ns: null, evidence: null, resource: null })
    expect(await getFitApResourceDetail(detailScope)).toMatchObject({ status: 'unknown', reason: 'current_absent' })
  })
})

it('enforces honest totals, exact cursor continuity and refuses silent truncation', () => {
  const proof = 'c'.repeat(64)
  const first = {
    site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44,
    status: 'observed' as const, source_id: '45', generation_id: '46', observed_at_ns: '47', evidence: 'b'.repeat(64),
    items: [{ ap_name: 'AP-01' }], group_names: ['default'], total_count: 3, filtered_total_count: 3,
    reported_states:{running:1,offline:1,other_known:0,unknown:1}, next_cursor: `${proof}:1`,
  }
  expect(() => assertFitApResourceCurrent(scope, first)).not.toThrow()
  expect(() => assertFitApResourceCurrent(scope, {...first,reported_states:null})).toThrow()
  expect(() => assertFitApResourceCurrent(scope, {...first,reported_states:{running:2,offline:1,other_known:0,unknown:1}})).toThrow()
  expect(() => assertFitApResourceCurrent(scope, {...first,reported_states:{running:-1,offline:3,other_known:0,unknown:1}})).toThrow()
  expect(fitApResourceCurrentPath(scope, first.next_cursor)).toContain(`cursor=${proof}%3A1`)
  expect(() => assertFitApResourceCurrent(scope, { ...first, next_cursor: null })).toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...first, total_count: 0 })).toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...first, next_cursor: `${proof}:2` })).toThrow()
  const second = { ...first, items: [{ ap_name: 'AP-02' }], next_cursor: `${proof}:2` }
  expect(() => assertFitApResourceCurrent(scope, second, first.next_cursor)).not.toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...second, next_cursor: `${'d'.repeat(64)}:2` }, first.next_cursor)).toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...second, next_cursor: null }, first.next_cursor)).toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...second, next_cursor: null }, second.next_cursor)).not.toThrow()
})

it('accepts only the exact selected unauthenticated observation, and distinguishes unknown from zero',async()=>{
  const selected={role:'BACKUP' as const,address:'192.0.2.44',sourceId:'45',generationId:'46',observedAtNs:'47',evidence:'b'.repeat(64)}
  const binding={site_id:41,launch_id:scope.launchId,ac_id:43,address_id:44,role:'BACKUP',address:selected.address,
    source_id:45,generation_id:46,observed_at_ns:'47',evidence:selected.evidence}
  const row={ap_name:'0011-2233-4455',apid:'7',state_raw:'J',model:'WA6624X',serial_number:'SN',dev_type:'Common',work_mode:'Normal',ap_mac:'001122334455'}
  const observed={...binding,status:'observed',reason:null,items:[row],total_count:2,next_offset:1}
  request.mockReset().mockResolvedValueOnce(observed)
  expect(await getFitApUnauthenticatedCurrent(scope,selected)).toEqual(observed)
  expect(request.mock.calls[0][0]).toContain('role=BACKUP&address=192.0.2.44&source_id=45&generation_id=46&observed_at_ns=47')
  expect(request.mock.calls[0][0]).toContain('offset=0')
  request.mockResolvedValueOnce({...observed,next_offset:null})
  expect(await getFitApUnauthenticatedCurrent(scope,selected,1)).toMatchObject({items:[row],next_offset:null})
  const unknown={...binding,status:'unknown',reason:'unsupported_or_rejected',items:[],total_count:null,next_offset:null}
  request.mockResolvedValueOnce(unknown)
  expect(await getFitApUnauthenticatedCurrent(scope,selected)).toEqual(unknown)
  const zero={...binding,status:'observed',reason:null,items:[],total_count:0,next_offset:null}
  request.mockResolvedValueOnce(zero)
  expect(await getFitApUnauthenticatedCurrent(scope,selected)).toEqual(zero)
  for(const invalid of [{...unknown,total_count:0},{...observed,evidence:'0'.repeat(64)},{...observed,role:'PRIMARY'},{...observed,next_offset:2}]){
    request.mockResolvedValueOnce(invalid)
    await expect(getFitApUnauthenticatedCurrent(scope,selected)).rejects.toThrow('观测范围无效')
  }
})
