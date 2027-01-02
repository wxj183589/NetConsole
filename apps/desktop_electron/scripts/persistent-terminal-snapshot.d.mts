import type {OwnedPersistentCatalog} from './persistent-catalog-launch.mjs'
import type {V2NativeTerminalSnapshotRequest} from '../src/shared/bridge'
export function saveNativeTerminalSnapshot(args:{
  owned:OwnedPersistentCatalog;request:V2NativeTerminalSnapshotRequest;isCurrent:()=>boolean
  confirm:(scope:{address:string;role:'PRIMARY'|'BACKUP';protocol:'SSH'|'TELNET';truncated:boolean})=>Promise<boolean>
  choose:(name:string)=>Promise<{canceled:boolean;filePath?:string}>;fetchImpl?:typeof fetch
}):Promise<'saved'|'cancelled'|'exists'|'failed'>
