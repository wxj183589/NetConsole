import type { DesktopResolvedTheme } from '../shared/bridge'

export const DESKTOP_SAFE_BACKGROUND_COLOR = '#0f141c'

const DESKTOP_THEME_BACKGROUND = Object.freeze({
  light: '#f4f6f8',
  dark: DESKTOP_SAFE_BACKGROUND_COLOR,
} satisfies Record<DesktopResolvedTheme, string>)

export function resolveDesktopBackgroundColor(theme: DesktopResolvedTheme): string {
  return DESKTOP_THEME_BACKGROUND[theme]
}
