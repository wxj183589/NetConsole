import { currentAppLocale } from './runtime'

const messages = {
  noRaw: ['没有可核证的本机原始回显', 'No verifiable local command output'],
  taskMismatch: ['任务回读与该条光衰历史不一致，未显示原始回显。', 'Task readback does not match this optical history record. Command output is hidden.'],
} as const

export function fitApOpticalHistoryLabel(key: keyof typeof messages): string {
  return messages[key][currentAppLocale() === 'en_US' ? 1 : 0]
}
