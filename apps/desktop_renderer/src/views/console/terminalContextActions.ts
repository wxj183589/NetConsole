const URL_PATTERN = /\bhttps?:\/\/[^\s<>"']+/i

export function extractTerminalUrl(text: string): string {
  const match = text.match(URL_PATTERN)
  return match?.[0]?.replace(/[),.;!?]+$/, '') || ''
}

export function quotePastedLines(text: string): string {
  return text
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map((line) => `'${line.replace(/'/g, "''")}'`)
    .join('\r')
}

export function isMultilinePaste(text: string): boolean {
  return /[\r\n]/.test(text)
}

export function describeTerminalPaste(text: string) {
  const lines = text.split(/\r\n?|\n/)
  return {
    lineCount: lines.length,
    hasEmptyLine: lines.some(line => !line.trim()),
    emptyLineCount: lines.filter(line => !line.trim()).length,
    hasConfigCommand: lines.some(line => /^\s*(?:system-view|configure\s+terminal|undo|delete|reset|reboot|format|shutdown|erase|reload|save)\b/i.test(line) || /恢复出厂|清除配置/.test(line)),
    preview: text.length > 2048 ? text.slice(0, 2048) + '…' : text,
  }
}

export function menuPosition(x: number, y: number, size: { width: number; height: number }, width: number, height: number) {
  const pad = 8
  const axis = (pointer: number, extent: number, limit: number) => {
    const start = pointer + extent <= limit - pad ? pointer : pointer - extent
    return Math.max(pad, Math.min(start, limit - extent - pad))
  }
  return { left: axis(x, size.width, width), top: axis(y, size.height, height) }
}

export function deviceWebUrl(address: string | undefined): string {
  const host = address?.trim()
  if (!host || !/^[\p{L}\p{N}.:[\]-]+$/u.test(host)) return ''
  const colonCount = host.split(':').length - 1
  if (colonCount === 1) return ''
  const authority = colonCount > 1 && !host.startsWith('[') ? '[' + host + ']' : host
  try {
    const url = new URL('https://' + authority + ':443')
    return url.hostname ? url.href : ''
  } catch {
    return ''
  }
}
