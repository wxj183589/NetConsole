/** A deliberately bounded clipboard representation of the current visible result page. */
export const MAX_HISTORY_CLIPBOARD_TEXT = 1_000_000

function sheetCell(value: string | number | null): string {
  const source = value === null ? '' : String(value)
  // Keep one physical row per visible result and make embedded separators explicit.
  const escaped = source.replace(/\\/g, '\\\\').replace(/\r/g, '\\r').replace(/\n/g, '\\n').replace(/\t/g, '\\t').replace(/\u0000/g, '\\0')
    .replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/gu, character => '\\u' + character.charCodeAt(0).toString(16).padStart(4, '0'))
  // External device messages/names are untrusted spreadsheet cells.
  return typeof value === 'string' && /^[\s\u0000-\u001f\u007f-\u009f]*[=+\-@"]/u.test(source)
    ? "'" + escaped : escaped
}

export function historyPageClipboard(headers: string[], rows: (string | number | null)[][]): string {
  if (!rows.length || !headers.length || rows.length > 100 || rows.some(row => row.length !== headers.length)) throw new Error('没有可复制的当前页')
  const text = [headers, ...rows].map(row => row.map(sheetCell).join('\t')).join('\r\n')
  if (text.length > MAX_HISTORY_CLIPBOARD_TEXT) throw new Error('当前页内容超过剪贴板容量，未复制')
  return text
}
