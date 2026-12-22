type Result = 'saved' | 'exists' | 'failed' | 'unconfirmed' | 'unavailable'
export function runTracksideApExcelExport(options: {
  owned: {
    siteId: string
    exportDirectory?: string
    exportTracksideApWorkbook?: (filename: string) => Promise<Result>
  }
  isCurrent: () => boolean
  choose: (suggested: string) => Promise<{ canceled: boolean; filePath?: string }>
}): Promise<Result | 'cancelled' | 'outside'>
