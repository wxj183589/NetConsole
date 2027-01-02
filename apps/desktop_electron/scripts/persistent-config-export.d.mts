import type {OwnedPersistentCatalog} from './persistent-catalog-launch.mjs'
import type {V2ConfigExportRequest} from '../src/shared/bridge'
export function validateNativeConfigExport(request:unknown):V2ConfigExportRequest
export function saveNativeConfigExport(args:{
  owned:OwnedPersistentCatalog;request:V2ConfigExportRequest;isCurrent():boolean;
  choose:(suggested:string,format:'txt'|'json'|'zip')=>Promise<{canceled:boolean;filePath?:string}>;
  fetchImpl?:typeof fetch;
}):Promise<'saved'|'cancelled'|'exists'|'failed'>
