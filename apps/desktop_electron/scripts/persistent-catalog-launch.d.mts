import type { BackendBuildIdentity, BackendStatus, V2NativeCollectionOperation, V2NativeCollectionResult, V2NativeTerminalDrain, V2OpticalBatchTarget, V2FitApOpticalSelection, V2ConfigBatchTarget, V2MeshCycleRequest, V2MeshCycleResult } from '../src/shared/bridge'
import type { StaticCatalogImportPreview, StaticCatalogImportStatus } from './persistent-catalog-import-action.mjs'

interface DirectApprovedCatalogActivation {
  readonly controlDirectory: string
  readonly controlVolumeId: string
  readonly controlFileId: string
  readonly siteId: string
  readonly pythonExecutable: string
  readonly backendSourceRoot: string
}

interface FixedOperatorCatalogActivation {
  readonly operatorDirectory: string
  readonly pythonExecutable: string
  readonly backendSourceRoot: string
}

interface FixedPackagedCatalogActivation {
  readonly operatorDirectory: string
  readonly backendExecutable: string
}

export type ApprovedCatalogActivation =
  | DirectApprovedCatalogActivation
  | FixedOperatorCatalogActivation
  | FixedPackagedCatalogActivation

export function validateCatalogApproval(approval: unknown): ApprovedCatalogActivation
export function isFitApOpticalSelection(value: unknown): value is V2FitApOpticalSelection

export type StaticExportResult = 'saved' | 'exists' | 'failed' | 'unconfirmed'
export type MachineTransferExportResult = StaticExportResult | 'unchanged' | 'recovered' | 'unsupported_static_extension'
export type MachineTransferImportResult = 'imported' | 'failed' | 'unconfirmed' | 'metadata_upgrade_required' | 'metadata_conflict'

export interface FitApCredentialScope {
  readonly launch_id: string
  readonly site_id: string
  readonly ac_id: string
  readonly fit_ap_id: string
  readonly address_id: string
  readonly role: 'PRIMARY' | 'BACKUP'
  readonly address: string
  readonly source_id: string
  readonly generation_id: string
  readonly controller_local_id: string
  readonly target_local_id: string
}
export function isTrustedFitApPromptSender(event: { sender: unknown; senderFrame?: { url: string } | null }, modal: { isDestroyed(): boolean; webContents: { mainFrame: unknown } }, expectedUrl: string): boolean
export interface SwitchCredentialScope {
  readonly launch_id: string
  readonly site_id: string
  readonly device_id: string
  readonly address_id: string
  readonly role: 'PRIMARY' | 'BACKUP'
  readonly address: string
  readonly source_id: string
  readonly generation_id: string
  readonly local_device_id: string
}
export interface AcResourceCredentialScope {
  readonly launch_id: string
  readonly site_id: string
  readonly ac_id: string
  readonly address_id: string
  readonly role: 'PRIMARY' | 'BACKUP'
  readonly address: string
  readonly source_id: string
  readonly generation_id: string
}
export interface V2SwitchStopProof {
  readonly task_id:string
  readonly session_id:string
  readonly state:string
  readonly outcome:string|null
  readonly fact_count:number|null
  readonly raw_receipt_sha256:string|null
  readonly drain:'DRAINED'|'DRAIN_PENDING'
}
export interface FitApCredentials { port: number; username: string; password: string }
export interface LocalSshCredentialScope {
  readonly site_id: string
  readonly device_id: string
  readonly address_id: string
  readonly role: 'PRIMARY' | 'BACKUP'
  readonly address: string
  readonly scope_key: string
  readonly configured: boolean
  readonly unreadable: boolean
}

export interface NativeTerminalCredentialScope {
  readonly site_id: string; readonly launch_id: string; readonly device_id: string; readonly address_id: string
  readonly role: 'PRIMARY' | 'BACKUP'; readonly address: string; readonly protocol: 'SSH' | 'TELNET'
}
export interface NativeTerminalSession {
  readonly session_handle: number | string; readonly device_id: number | string; readonly address_id: number | string
  readonly role: 'PRIMARY' | 'BACKUP'; readonly address: string; readonly protocol: 'SSH' | 'TELNET'
  readonly state: 'OPEN' | 'CONNECTING' | 'CLOSING' | 'DRAIN_UNCONFIRMED'
}
export type NativeTerminalOpenResult = NativeTerminalSession | 'failed' | 'unconfirmed'
  | { readonly status: 'unconfirmed'; readonly drain: V2NativeTerminalDrain }
export interface ConfigSaveForceScope {
  readonly launch_id: string; readonly site_id: string; readonly source_id: string; readonly generation_id: string
  readonly local_device_id: string; readonly device_id: string; readonly address_id: string
  readonly role: 'PRIMARY' | 'BACKUP'; readonly address: string
}
export interface ConfigSaveForceResult {
  readonly site_id: string; readonly launch_id: string; readonly device_id: string; readonly address_id: string
  readonly task_id: string; readonly session_id: string; readonly status: 'observed' | 'failed' | 'cancelled' | 'unconfirmed'
  readonly drain: 'DRAINED' | 'DRAIN_PENDING'; readonly raw_receipt_sha256: string | null
}
export function executeConfigSaveForce(
  baseUrl: string, token: string, prepared: Pick<PreparedConfigSaveForce, 'scope' | 'task_id' | 'session_id'>,
  requestId: string, fetchImpl?: typeof fetch,
): Promise<ConfigSaveForceResult>
export interface PreparedConfigSaveForce {
  readonly scope: ConfigSaveForceScope; readonly task_id: string; readonly session_id: string
  provide(credentials: FitApCredentials): Promise<'accepted' | 'failed' | 'unconfirmed'>
  useSaved(scopeKey: string): Promise<'accepted' | 'failed' | 'unconfirmed'>
  execute(): Promise<ConfigSaveForceResult | 'failed' | 'unconfirmed'>
  cancel(): Promise<'drained' | 'unconfirmed' | 'failed'>
  recover(): Promise<'drained' | 'unconfirmed' | 'failed'>
}
export interface ConfigSaveForcePlan {
  readonly kind: 'ac' | 'switch' | 'mr'; readonly software_version: string
  readonly profile_id: string; readonly command: 'save force'; readonly target: ConfigSaveForceScope
  confirm(): Promise<PreparedConfigSaveForce | 'failed' | 'unconfirmed'>
}
export function isConfigSaveForceProfile(kind: unknown, profileId: unknown): boolean
export interface OwnedPersistentCatalog {
  readonly getCatalogReadCapability?: () => Promise<Readonly<{
    entityModel: 'fit-ap-split-v4-readonly'
    siteId: string
    launchId: string
  }>>
  readonly baseUrl: string
  readonly launchId: string
  readonly siteId: string
  readonly token: string
  readonly siteChoices: readonly string[]
  readonly siteLabels?: Readonly<Record<string,string>>
  onSiteLabelsChanged?(listener:(labels:Readonly<Record<string,string>>)=>void):()=>void
  readonly copyReadonly: boolean
  readonly copyReaderScope?: Readonly<{ digest: string; siteId: string; directory: string; originBinding: string; selection?: Readonly<{directory:string;manifest_path:string}> }>
  readonly prepareCopyRecovery?: (directory:string,manifestPath:string,destinationParent:string)=>Promise<'failed'|'unconfirmed'|'exists'|Readonly<{
    siteId:string;target:string;manifestSha256:string;run():Promise<StaticExportResult>
  }>>
  readonly previewSelectedCopyReader?: (directory:string,manifestPath:string)=>Promise<'failed'|'unconfirmed'|Readonly<{
    digest:string;siteId:string;directory:string;manifestSha256:string;originBinding:string;confirm():boolean
  }>>
  getBackendStatus(): Promise<BackendStatus>
  getBackendBuild(): Promise<BackendBuildIdentity>
  onBackendStatusChanged(listener: (status: BackendStatus) => void): () => void
  interruptedWriterExited?(): boolean
  observeStablePrimaryWriter?(onStable: () => void): () => void
  readonly importSiteId?: string
  readonly importPreview?: StaticCatalogImportPreview
  readonly importStaticSnapshot?: () => Promise<StaticCatalogImportStatus>
  readonly exportSelectedStatic?: (path: string) => Promise<StaticExportResult>
  readonly exportSelectedStaticUpgrade?: (basePath: string,path: string) => Promise<StaticExportResult>
  readonly previewSelectedStaticUpgrade?: (path: string) => Promise<StaticCatalogImportStatus | "unchanged" | Readonly<{previewId:string;preview:Readonly<{site_id:string;base_snapshot_sha256:string;target_snapshot_sha256:string;counts:Readonly<Record<string,number>>;review?:ReadonlyArray<readonly [string,string,string]>}>}>>
  readonly applySelectedStaticUpgrade?: (previewId: string) => Promise<StaticCatalogImportStatus>
  readonly previewSelectedStatic?: (path: string) => Promise<StaticCatalogImportStatus | Readonly<{ previewId: string; preview: StaticCatalogImportPreview }>>
  readonly importSelectedStatic?: (previewId: string) => Promise<StaticCatalogImportStatus>
  readonly exportDirectory?: string
  readonly exportStaticSnapshot?: (filename: string) => Promise<StaticExportResult>
  readonly machineTransferDirectory?: string
  readonly machineTransferSourceId?: string
  readonly machineTransferGenerationId?: string
  readonly exportMachineTransfer?: (filename: string) => Promise<MachineTransferExportResult>
  readonly exportMachineReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly exportMachineLldpReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly exportMachineOpticalReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly exportMachineHeartbeatReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly importMachineHeartbeatReturn?: (filename: string) => Promise<MachineTransferImportResult>
  readonly exportMachineQuickPingReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly importMachineQuickPingReturn?: (filename: string) => Promise<MachineTransferImportResult>
  readonly exportMachineSyslogReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly importMachineSyslogReturn?: (filename: string) => Promise<MachineTransferImportResult>
  readonly exportMachineMrMeshReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly importMachineMrMeshReturn?: (filename: string) => Promise<MachineTransferImportResult>
  readonly exportMachineAcMeshReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly importMachineAcMeshReturn?: (filename: string) => Promise<MachineTransferImportResult>
  readonly exportMachineRuntimeLldpReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly importMachineRuntimeLldpReturn?: (filename: string) => Promise<MachineTransferImportResult>
  readonly exportMachineRuntimeOpticalReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly importMachineRuntimeOpticalReturn?: (filename: string) => Promise<MachineTransferImportResult>
  readonly exportMachineRuntimeBaseReturn?: (filename: string) => Promise<MachineTransferExportResult>
  readonly importMachineRuntimeBaseReturn?: (filename: string) => Promise<MachineTransferImportResult>
  readonly importMachineTransfer?: (filename: string) => Promise<MachineTransferImportResult>
  readonly exportTracksideApWorkbook?: (filename: string) => Promise<StaticExportResult>
  readonly stoppedSiteCopyTarget?: string
  readonly copyStoppedSite?: () => Promise<StaticExportResult>
  readonly prepareSelectedStoppedCopy?: (backupParent:string)=>Promise<'failed'|'unconfirmed'|Readonly<{
    target:string;run():Promise<StaticExportResult>
  }>>
  readonly prepareConfigSchemaUpgrade?: (backupParent:string)=>Promise<'failed'|'unconfirmed'|Readonly<{
    target:string;run():Promise<'upgraded'|'rolled_back'|'failed'|'unconfirmed'>
  }>>
  readonly prepareConfigSaveForceSchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareDeviceDiagnosticSchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareMrSwitchHistorySchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareQuickPingHistorySchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareMrMeshLinkCurrentSchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareMrRadioStatisticsSchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareMrOnlineSessionSchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareSyslogReporterRoleSchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareVehicleQualityExportSchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly prepareAcMeshLinkHistorySchemaUpgrade?: OwnedPersistentCatalog["prepareConfigSchemaUpgrade"]
  readonly configSchemaUpgradeConfirmed?: boolean
  readonly fitApCredentialScope?: FitApCredentialScope
  readonly provideFitApCredential?: (credentials: FitApCredentials) => Promise<'accepted' | 'failed' | 'unconfirmed'>
  readonly collectFitApOptical?: () => Promise<V2NativeCollectionResult>
  readonly switchCredentialScope?: SwitchCredentialScope
  readonly provideSwitchCredential?: (credentials: FitApCredentials) => Promise<'accepted' | 'failed' | 'unconfirmed'>
  readonly collectSwitchLldp?: () => Promise<V2NativeCollectionResult>
  readonly acResourceCredentialScope?: AcResourceCredentialScope
  readonly provideAcResourceCredential?: (credentials: FitApCredentials) => Promise<'accepted' | 'failed' | 'unconfirmed'>
  readonly collectAcResource?: () => Promise<V2NativeCollectionResult>
  readonly mrMeshCredentialScope?: SwitchCredentialScope
  readonly provideMrMeshCredential?: (credentials: FitApCredentials) => Promise<'accepted' | 'failed' | 'unconfirmed'>
  readonly collectMrMesh?: () => Promise<V2NativeCollectionResult>
  readonly acMeshCredentialScope?: SwitchCredentialScope
  readonly provideAcMeshCredential?: (credentials: FitApCredentials) => Promise<'accepted' | 'failed' | 'unconfirmed'>
  readonly collectAcMesh?: () => Promise<V2NativeCollectionResult>
  readonly localSshStatus?: (deviceId:string,addressId:string) => Promise<LocalSshCredentialScope | 'failed' | 'unconfirmed'>
  readonly saveLocalSsh?: (scope:LocalSshCredentialScope,credentials:FitApCredentials) => Promise<'accepted' | 'failed' | 'unconfirmed'>
  readonly resetLocalSsh?: (scope:LocalSshCredentialScope) => Promise<'accepted' | 'failed' | 'unconfirmed'>
  readonly runtimeTerminalEnabled?: true
  readonly configSaveForceEnabled?: true
  readonly prepareConfigSaveForce?: (deviceId: string, addressId: string) => Promise<ConfigSaveForcePlan | 'failed' | 'unconfirmed'>
  readonly prepareRuntimeTerminal?: (deviceId:string,addressId:string,protocol:'SSH'|'TELNET') => Promise<'failed'|'unconfirmed'|{
    scope:NativeTerminalCredentialScope
    provide(credentials:FitApCredentials):Promise<NativeTerminalOpenResult>
    useSaved(scopeKey:string):Promise<NativeTerminalOpenResult>
    cancel():Promise<'cancelled'|'failed'|'unconfirmed'>
  }>
  readonly startMeshCycle?: (request:V2MeshCycleRequest)=>Promise<'failed'|'unconfirmed'|Extract<V2MeshCycleResult,{status:'accepted'}>>
  readonly startConfigBatch?: (targets: readonly V2ConfigBatchTarget[]) => Promise<'failed' | 'unconfirmed' | {status:'accepted',batchId:string}>
  readonly startOpticalBatch?: (targets: readonly V2OpticalBatchTarget[]) => Promise<'failed' | {status:'accepted'|'unconfirmed',batchId:string}>
  readonly prepareRuntimeSftpDirectory?: (handle:string,directory:string,name:string)=>
    Promise<'failed'|'exists'|'unconfirmed'|{requestId:string;scope:{target:string;session:NativeTerminalSession}}>
  readonly prepareRuntimeSftpRename?: (handle:string,source:string,name:string)=>
    Promise<'failed'|'exists'|'unconfirmed'|{requestId:string;scope:{source:string;target:string;session:NativeTerminalSession}}>
  readonly prepareRuntimeSftpDelete?: (handle:string,source:string)=>
    Promise<'failed'|'exists'|'unconfirmed'|{requestId:string;scope:{source:string;session:NativeTerminalSession}}>
  readonly prepareRuntimeSftpUpload?: (handle:string,directory:string,name:string,length:number,digest:string)=>
    Promise<'failed'|'exists'|'unconfirmed'|{requestId:string;scope:{target:string;session:NativeTerminalSession}}>
  readonly runtimeCollectionOperations?: readonly V2NativeCollectionOperation[]
  readonly prepareRuntimeCollection?: (operation: V2NativeCollectionOperation, deviceId: string, addressId: string, radio?: 1 | 2 | 3, bindOpticalRecovery?: (recover: () => Promise<boolean>) => void, opticalSelection?: V2FitApOpticalSelection) => Promise<'failed' | 'unconfirmed' | {
    scope: FitApCredentialScope | SwitchCredentialScope | AcResourceCredentialScope
    localSshStatus?(): Promise<LocalSshCredentialScope | 'failed' | 'unconfirmed'>
    provide(credentials: FitApCredentials): Promise<'accepted' | 'failed' | 'unconfirmed'>
    provideSaved(saved: LocalSshCredentialScope): Promise<'accepted' | 'failed' | 'unconfirmed'>
    collect(): Promise<V2NativeCollectionResult>
    recover?(allowPrepared?: boolean): Promise<boolean>
    stop?(): Promise<V2SwitchStopProof|undefined>
    cancel(): Promise<'cancelled' | 'failed' | 'unconfirmed'>
  }>
  close(): Promise<void>
}

export function dispatchCatalogDesktopEntry<T>(argv: readonly string[], packaged: boolean, entry: {
  catalog: () => T; product: () => T; blocked: () => T
}): T

export function launchApprovedCatalog(approved: ApprovedCatalogActivation, options?: { requestedSiteId?: string; copyReaderDigest?: string; copyReaderSelection?: Readonly<{directory:string;manifest_path:string}>; returnOriginBinding?: string; timeoutMs?: number; surface?: 'catalog' | 'product' }): Promise<OwnedPersistentCatalog>

export function catalogChildInvocation(surface: 'catalog' | 'product', parentEnv: Record<string, string | undefined>, packaged?: boolean): { args: string[]; env: Record<string, string | undefined> }
