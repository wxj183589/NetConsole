import { describe, expect, it } from 'vitest'
import { describeTerminalPaste, deviceWebUrl, menuPosition, extractTerminalUrl, isMultilinePaste, quotePastedLines } from './terminalContextActions'

describe('terminal context action helpers', () => {
  it('extracts HTTP links and trims terminal punctuation', () => {
    expect(extractTerminalUrl('See https://example.test/path?q=1, for details')).toBe('https://example.test/path?q=1')
    expect(extractTerminalUrl('ssh://example.test')).toBe('')
  })

  it('quotes every pasted line and escapes embedded single quotes', () => {
    expect(quotePastedLines("display version\r\nsay 'hello'")).toBe("'display version'\r'say ''hello'''")
    expect(quotePastedLines('single line')).toBe("'single line'")
  })

  it('detects multiline clipboard content', () => {
    expect(isMultilinePaste('one\ntwo')).toBe(true)
    expect(isMultilinePaste('one')).toBe(false)
  })

  it('checks lines beyond the preview for empty lines and configuration commands', () => {
    const text = 'x'.repeat(2500) + '\r\n \nreboot\rdisplay clock'
    expect(describeTerminalPaste(text)).toEqual({
      lineCount: 4, hasEmptyLine: true, emptyLineCount: 1, hasConfigCommand: true, preview: 'x'.repeat(2048) + '…',
    })
  })
})

it('opens above and left of the bottom-right pointer', () => {
  expect(menuPosition(1279, 719, { width: 170, height: 260 }, 1280, 720)).toEqual({ left: 1109, top: 459 })
})
it.each([
  ['192.0.2.10', 'https://192.0.2.10/'],
  ['2001:db8::10', 'https://[2001:db8::10]/'],
  ['router.example', 'https://router.example/'],
  ['https://host.test', ''], ['user@host.test', ''],
])('builds an HTTPS address for %s', (address, expected) => {
  expect(deviceWebUrl(address)).toBe(expected)
})
