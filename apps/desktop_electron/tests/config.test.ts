import { describe, expect, it } from 'vitest'

import {
  DESKTOP_SAFE_BACKGROUND_COLOR,
  resolveDesktopBackgroundColor,
} from '../src/main/config'

describe('desktop config', () => {
  it('uses a safe dark initial background and fixed resolved-theme colors', () => {
    expect(DESKTOP_SAFE_BACKGROUND_COLOR).toBe('#0f141c')
    expect(resolveDesktopBackgroundColor('light')).toBe('#f4f6f8')
    expect(resolveDesktopBackgroundColor('dark')).toBe('#0f141c')
  })
})
