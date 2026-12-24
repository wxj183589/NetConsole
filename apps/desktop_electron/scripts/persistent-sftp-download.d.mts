import type { OwnedPersistentCatalog } from './persistent-catalog-launch.mjs'
export function saveNativeSftpDownload(value:{
  owned:OwnedPersistentCatalog, handle:string, remotePath:string, isCurrent:()=>boolean,
  choose:(suggested:string)=>Promise<{canceled:boolean;filePath?:string}>, fetchImpl?:typeof fetch, onPublished?:(proof:NativeSftpSavedProof)=>void,
}):Promise<'saved'|'cancelled'|'exists'|'failed'>

type NativeSftpSavedProof={destination:string;dev:number;ino:number;size:number;mtimeMs:number;parentDev:number;parentIno:number}
export function createNativeSftpSavedReceipts():{
  remember(handle:string,proof:NativeSftpSavedProof):string
  reveal(handle:string,receipt:string,isCurrent:()=>boolean,show:(path:string)=>void):Promise<boolean>
}
