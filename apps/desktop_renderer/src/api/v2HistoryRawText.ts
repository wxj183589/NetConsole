/** Decode externally produced Raw previews as UTF-8 first, then H3C-compatible GB18030. */
export function decodeV2HistoryRawText(bytes: Uint8Array, truncated = false): string {
  // A bounded preview can end before the last character's bytes are available.
  const options = { stream: truncated }
  for (const encoding of ['utf-8', 'gb18030'] as const) {
    try {
      return new TextDecoder(encoding, { fatal: true }).decode(bytes, options)
    } catch {
      // Try the next supported device-text encoding.
    }
  }
  return new TextDecoder('utf-8').decode(bytes, options)
}
