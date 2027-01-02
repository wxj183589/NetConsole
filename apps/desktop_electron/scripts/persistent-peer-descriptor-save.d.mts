import type { OwnedPersistentCatalog } from './persistent-catalog-launch.mjs'
export function savePeerDescriptor(args:{
  owned:OwnedPersistentCatalog;request:unknown;isCurrent:()=>boolean;
  choose:(name:string)=>Promise<{canceled:boolean;filePath?:string}>
}):Promise<'saved'|'cancelled'|'exists'|'failed'>
