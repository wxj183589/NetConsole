import type {ApprovedCatalogActivation} from './persistent-catalog-launch.mjs'
export function runPersistentFirstImport(approval:ApprovedCatalogActivation, options:{
  choosePackage:()=>Promise<{canceled:boolean;filePaths:string[]}>
  chooseParent:()=>Promise<{canceled:boolean;filePaths:string[]}>
  confirm:(preview:{display_name:string;site_id:number|string;devices:number;organizations:number;source_snapshot_sha256:string;installed_snapshot_sha256:string;target:string})=>Promise<boolean>
}):Promise<'created'|'cancelled'|'failed'|'unconfirmed'>
