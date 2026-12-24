import type {OwnedPersistentCatalog} from './persistent-catalog-launch.mjs'
export function deleteNativeSftpFile(args:{
  owned:OwnedPersistentCatalog;handle:string;remoteSource:string;isCurrent:()=>boolean;
  confirm:(scope:{remoteSource:string;address:string;role:'PRIMARY'|'BACKUP'})=>Promise<boolean>;fetchImpl?:typeof fetch
}):Promise<'deleted'|'cancelled'|'failed'|'unconfirmed'>
