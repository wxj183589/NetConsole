import { expect, it } from 'vitest'
import { historyPageClipboard } from './nativeHistoryPageClipboard'

it('preserves visible evidence and escapes log separators and formula-like cells without truncation', () => {
  expect(historyPageClipboard(['时间', '消息', '证据'], [['2026-12-21T08:30:00+08:00', '=CMD()\tline\nnext', '已核验事实']]))
    .toBe("时间\t消息\t证据\r\n2026-12-21T08:30:00+08:00\t'=CMD()\\tline\\nnext\t已核验事实")
  expect(historyPageClipboard(['设备'], [['  @sum(1)']])).toBe("设备\r\n'  @sum(1)")
  expect(historyPageClipboard(['设备'], [['"=SUM(1)"']])).toBe("设备\r\n'\"=SUM(1)\"")
  expect(historyPageClipboard(['值'], [[null], [-2]])).toBe('值\r\n\r\n-2')
})

it('keeps device control characters and Unicode line separators out of the clipboard text', () => {
  const message = '\u001b[31m\u000b\u007f\u0085\u009b\u2028\u2029:\\u001b'
  expect(historyPageClipboard(['消息'], [[message], ['\u0001=1']]))
    .toBe("消息\r\n\\u001b[31m\\u000b\\u007f\\u0085\\u009b\\u2028\\u2029:\\\\u001b\r\n'\\u0001=1")
})

it('refuses empty, oversized and irregular pages instead of silently discarding evidence', () => {
  expect(() => historyPageClipboard(['消息'], [])).toThrow()
  expect(() => historyPageClipboard(['消息'], [['x'.repeat(1_000_000)]])).toThrow('超过')
  expect(() => historyPageClipboard(['消息'], [['a', 'b']])).toThrow()
})
