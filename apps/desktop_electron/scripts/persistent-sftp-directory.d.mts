import type {OwnedPersistentCatalog} from './persistent-catalog-launch.mjs'
export function createNativeSftpDirectory(args:{
  owned:OwnedPersistentCatalog;handle:string;remoteDirectory:string;name:string;isCurrent:()=>boolean;
  confirm:(scope:{remotePath:string;address:string;role:'PRIMARY'|'BACKUP'})=>Promise<boolean>;fetchImpl?:typeof fetch
}):Promise<'created'|'cancelled'|'exists'|'failed'|'unconfirmed'>
