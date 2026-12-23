import type { OwnedPersistentCatalog } from './persistent-catalog-launch.mjs'
export function saveNativeSftpDownload(value:{
  owned:OwnedPersistentCatalog, handle:string, remotePath:string, isCurrent:()=>boolean,
  choose:(suggested:string)=>Promise<{canceled:boolean;filePath?:string}>, fetchImpl?:typeof fetch,
}):Promise<'saved'|'cancelled'|'exists'|'failed'>
