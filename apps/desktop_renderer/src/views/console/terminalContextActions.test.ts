import { describe, expect, it } from 'vitest'
import {
  describeTerminalPaste,
  deviceWebUrl,
  extractTerminalUrl,
  isMultilinePaste,
  quotePastedLines,
  terminalPasteLines,
  terminalPasteRemainder,
} from './terminalContextActions'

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

  it('keeps original line numbers and a safe retry remainder for sequential paste', () => {
    const lines = terminalPasteLines('display version\r\n\r\ndisplay clock\r\n')
    expect(lines).toEqual([
      { lineNumber: 1, text: 'display version', payload: 'display version\r' },
      { lineNumber: 2, text: '', payload: '\r' },
      { lineNumber: 3, text: 'display clock', payload: 'display clock\r' },
    ])
    expect(terminalPasteRemainder(lines, 1)).toBe('\ndisplay clock\n')
    expect(terminalPasteRemainder(lines, 2)).toBe('display clock\n')
  })

  it('supports an original line offset when retrying a remainder', () => {
    expect(terminalPasteLines('display clock\n', 3)).toEqual([
      { lineNumber: 3, text: 'display clock', payload: 'display clock\r' },
    ])
  })
})

it.each([
  ['192.0.2.10', 'https://192.0.2.10/'],
  ['2001:db8::10', 'https://[2001:db8::10]/'],
  ['router.example', 'https://router.example/'],
  ['https://host.test', ''], ['user@host.test', ''],
])('builds an HTTPS address for %s', (address, expected) => {
  expect(deviceWebUrl(address)).toBe(expected)
})
