import type {OwnedPersistentCatalog} from './persistent-catalog-launch.mjs'
export function renameNativeSftpFile(args:{
  owned:OwnedPersistentCatalog;handle:string;remoteSource:string;name:string;isCurrent:()=>boolean;
  confirm:(scope:{remoteSource:string;remotePath:string;address:string;role:'PRIMARY'|'BACKUP'})=>Promise<boolean>;fetchImpl?:typeof fetch
}):Promise<'renamed'|'cancelled'|'exists'|'failed'|'unconfirmed'>
