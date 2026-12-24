import { apiRequest } from './client'
import type { RailPlacementScope } from './v2RailPlacement'
import type { DeviceBatchDestination } from './v2DeviceInventory'
import type { IntegerWireId } from './v2IntegerCatalog'
export interface RailBaseData {
  site_id:IntegerWireId;launch_id:string;
  stations:{org_id:IntegerWireId;name:string;parent_org_id:IntegerWireId|null;parent_name:string|null}[];
  segments:{segment_id:IntegerWireId;from_org_id:IntegerWireId;to_org_id:IntegerWireId;from_station:string;to_station:string;direction:string}[];
  homes:{org_id:IntegerWireId;name:string;kind:string;parent_org_id:IntegerWireId|null;parent_name:string|null}[];
  vehicles:{vehicle_id:IntegerWireId;fleet_code:string;home_org_id:IntegerWireId|null;home_name:string|null}[];
}
function path(scope:RailPlacementScope,create=false) {
  return '/api/v2/integer/catalog/rail-base-data'+(create?'/vehicles':'')+'?'+new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
}
export function getRailBaseData(scope:RailPlacementScope,signal?:AbortSignal){return apiRequest<RailBaseData>(path(scope),{signal,coalesce:false})}
export function addRailVehicle(scope:RailPlacementScope,fleetCode:string,home:DeviceBatchDestination|null){return apiRequest<RailBaseData&{vehicle_id:IntegerWireId}>(path(scope,true),{method:'POST',body:JSON.stringify({fleet_code:fleetCode,home}),coalesce:false})}
export function editRailVehicle(scope:RailPlacementScope,vehicleId:string,fleetCode:string,home:DeviceBatchDestination|null,expectedFleetCode:string,expectedHomeOrgId:string|null){
  const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
  return apiRequest<RailBaseData&{vehicle_id:IntegerWireId}>(`/api/v2/integer/catalog/rail-base-data/vehicles/${encodeURIComponent(vehicleId)}?${params}`,
    {method:'PUT',body:JSON.stringify({fleet_code:fleetCode,home,expected_fleet_code:expectedFleetCode,expected_home_org_id:expectedHomeOrgId}),coalesce:false})
}
