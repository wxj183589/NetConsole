import { describe, expect, it } from 'vitest'

import { canRetryDeviceTaskResult } from './deviceTaskRetry'

const failed = [{ status: 'failed' as const }]

describe('canRetryDeviceTaskResult', () => {
  it('allows retrying failed terminal work', () => {
    expect(canRetryDeviceTaskResult('FAILED', false, failed)).toBe(true)
    expect(canRetryDeviceTaskResult('PARTIAL_SUCCESS', false, failed)).toBe(true)
  })

  it('does not offer retry for cancelled or active work', () => {
    expect(canRetryDeviceTaskResult('CANCELLED', false, failed)).toBe(false)
    expect(canRetryDeviceTaskResult('RUNNING', false, failed)).toBe(false)
    expect(canRetryDeviceTaskResult('RETRYING', false, failed)).toBe(false)
  })

  it('does not retry generated configuration work or successful items', () => {
    expect(canRetryDeviceTaskResult('FAILED', true, failed)).toBe(false)
    expect(canRetryDeviceTaskResult('FAILED', false, [{ status: 'success' }])).toBe(false)
  })
})
