import type { BackendDownloadRequest } from '../shared/bridge'
import { validateBackendDownloadRequest } from '../shared/validation'
const paths=new Set([
  '/api/v2/integer/catalog/devices/batch-create/template',
  '/api/v2/integer/catalog/device-archive/export',
  '/api/v2/integer/catalog/rail-base-data/export',
  '/api/v2/integer/catalog/fit-ap-inventory/export',
  '/api/v2/integer/catalog/trackside-ap/export',
  '/api/v2/integer/catalog/ac-fit-ap-resources/export',
  '/api/v2/integer/unattended/history/export',
  '/api/v2/integer/history-index/wmesh-event-export',
  '/api/v2/integer/history-index/syslog-unassociated-export',
  '/api/v2/integer/history-index/mesh-observation-export',
  '/api/v2/integer/heartbeat/history',
  '/api/v2/integer/local-diagnostic/wireless-export',
])
export function validatePersistentArtifactRequest(value:unknown,scope:{siteId:string;launchId:string}):BackendDownloadRequest{
  if(!value||typeof value!=='object'||Object.keys(value).some(k=>!['apiPath','query','suggestedName','filters'].includes(k)))
    throw new TypeError('Native V2 export requires an independent Save dialog')
  const request=validateBackendDownloadRequest(value)
  if(!paths.has(request.apiPath)&&!/^\/api\/v2\/integer\/collection-history\/[1-9][0-9]{0,18}\/raw$/.test(request.apiPath)
    &&!/^\/api\/v2\/integer\/tasks\/history\/[1-9][0-9]{0,18}\/raw$/.test(request.apiPath)
    &&!/^\/api\/v2\/integer\/history-index\/(?:mr|ac)-mesh\/[1-9][0-9]{0,18}\/result\/raw$/.test(request.apiPath))
    throw new TypeError('Unapproved native V2 export route')
  const heartbeatRaw = request.apiPath === '/api/v2/integer/heartbeat/history'
  if(request.query?.site_id!==scope.siteId
    ||(heartbeatRaw ? request.query?.launch_id!==scope.launchId : request.query?.requested_launch_id!==scope.launchId))
    throw new TypeError('Native V2 export scope changed')
  if (heartbeatRaw && !request.suggestedName.toLowerCase().endsWith('.raw')) throw new TypeError('Heartbeat Raw requires .raw file')
  return request
}
