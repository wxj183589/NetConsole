/** Decode externally produced Raw previews as UTF-8 first, then H3C-compatible GB18030. */
export function decodeV2HistoryRawText(bytes: Uint8Array): string {
  for (const encoding of ['utf-8', 'gb18030'] as const) {
    try {
      return new TextDecoder(encoding, { fatal: true }).decode(bytes)
    } catch {
      // Try the next supported device-text encoding.
    }
  }
  return new TextDecoder('utf-8').decode(bytes)
}
