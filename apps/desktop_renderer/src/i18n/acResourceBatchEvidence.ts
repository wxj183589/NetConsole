import { currentAppLocale } from './runtime'

const messages = {
  open: ['本次证据', 'Batch evidence'],
  history: ['地址历史', 'Address history'],
  close: ['关闭', 'Close'],
  primary: ['主管理地址', 'Primary management address'],
  backup: ['备用管理地址', 'Backup management address'],
  reason: ['批次原因', 'Batch reason'],
  taskState: ['任务回读', 'Task readback'],
  loading: ['正在读取本次证据…', 'Reading evidence for this batch…'],
  noReceipt: ['本次目标没有可核证的原始回显。', 'No verifiable command output is available for this batch target.'],
  taskUnavailable: ['本次任务状态无法回读，保留批次记录。', 'Task readback is unavailable. The batch record remains visible.'],
  taskMismatch: ['任务回读与本次批次记录不一致，未显示原始回显。', 'Task readback does not match this batch record. Command output is hidden.'],
  rawUnavailable: ['本次原始回显读取或校验失败。', 'Command output could not be read or verified for this batch.'],
  command: ['已核验的命令回显', 'Verified command output'],
  emptyOutput: ['此命令的原始回显为空。', 'The raw output for this command is empty.'],
  truncated: ['仅预览此命令的前 8192 个字符。', 'Preview shows the first 8192 characters of this command output.'],
  capture_or_verified_readback_failed: ['采集或证据回读失败', 'Collection or evidence readback failed'],
  individual_task_stopped: ['本次任务已停止', 'This task was stopped'],
  stopped_before_admission: ['准入前已停止', 'Stopped before admission'],
  stopped_or_expired_before_dispatch: ['派发前已停止或超时', 'Stopped or expired before dispatch'],
  group_not_admitted: ['批次预检未通过，目标未提交', 'Batch preflight did not pass. The target was not submitted.'],
  target_or_saved_credential_unavailable: ['目标或已保存凭据不可用', 'The target or saved credential is unavailable'],
} as const

export function acResourceBatchEvidenceLabel(key: keyof typeof messages): string {
  return messages[key][currentAppLocale() === 'en_US' ? 1 : 0]
}

export function acResourceBatchReasonLabel(reason: string): string {
  return Object.hasOwn(messages, reason) ? acResourceBatchEvidenceLabel(reason as keyof typeof messages) : reason
}
