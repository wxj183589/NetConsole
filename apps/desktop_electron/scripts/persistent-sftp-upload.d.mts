import type {OwnedPersistentCatalog} from './persistent-catalog-launch.mjs'
export function uploadNativeSftpFile(args:{
  owned:OwnedPersistentCatalog; handle:string; remoteDirectory:string; isCurrent():boolean;
  choose():Promise<{canceled:boolean;filePaths:string[]}>;
  confirm(scope:{localPath:string;remotePath:string;address:string;role:'PRIMARY'|'BACKUP';bytes:number}):Promise<boolean>;
  fetchImpl?:typeof fetch;
}):Promise<'uploaded'|'cancelled'|'exists'|'failed'|'unconfirmed'>
