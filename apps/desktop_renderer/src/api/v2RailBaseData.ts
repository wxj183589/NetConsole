import { apiRequest } from './client'
import type { RailPlacementScope } from './v2RailPlacement'
import type { DeviceBatchDestination } from './v2DeviceInventory'
import type { IntegerWireId } from './v2IntegerCatalog'
export interface VehicleOperatingScope {
  station_ids: IntegerWireId[]
  segment_ids: IntegerWireId[]
}
type VehicleOperatingScopeRequest = { [Key in keyof VehicleOperatingScope]: string[] }
export interface RailBaseData {
  site_id:IntegerWireId;launch_id:string;
  stations:{org_id:IntegerWireId;name:string;parent_org_id:IntegerWireId|null;parent_name:string|null}[];
  segments:{segment_id:IntegerWireId;from_org_id:IntegerWireId;to_org_id:IntegerWireId;from_station:string;to_station:string;direction:string}[];
  homes:{org_id:IntegerWireId;name:string;kind:string;parent_org_id:IntegerWireId|null;parent_name:string|null}[];
  vehicles:{vehicle_id:IntegerWireId;fleet_code:string;home_org_id:IntegerWireId|null;home_name:string|null;operating_scope:VehicleOperatingScope}[];
  vehicle_assignments:{assignment_id:IntegerWireId;vehicle_id:IntegerWireId;fleet_code:string;device_id:IntegerWireId;device_name:string;address_id:IntegerWireId;address:string;role:'PRIMARY'|'BACKUP';effective_from:string;effective_until:string|null}[];
  vehicle_assignment_schema_enabled:boolean;
  mr_addresses:{device_id:IntegerWireId;device_name:string;address_id:IntegerWireId;address:string;role:'PRIMARY'|'BACKUP'}[];
}
function path(scope:RailPlacementScope,create=false) {
  return '/api/v2/integer/catalog/rail-base-data'+(create?'/vehicles':'')+'?'+new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
}
export function getRailBaseData(scope:RailPlacementScope,signal?:AbortSignal){return apiRequest<RailBaseData>(path(scope),{signal,coalesce:false})}
export function addRailVehicle(scope:RailPlacementScope,fleetCode:string,home:DeviceBatchDestination|null,operatingScope:VehicleOperatingScopeRequest){return apiRequest<RailBaseData&{vehicle_id:IntegerWireId}>(path(scope,true),{method:'POST',body:JSON.stringify({fleet_code:fleetCode,home,operating_scope:operatingScope}),coalesce:false})}
export function editRailVehicle(scope:RailPlacementScope,vehicleId:string,fleetCode:string,home:DeviceBatchDestination|null,expectedFleetCode:string,expectedHomeOrgId:string|null,operatingScope:VehicleOperatingScopeRequest,expectedOperatingScope:VehicleOperatingScopeRequest){
  const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
  return apiRequest<RailBaseData&{vehicle_id:IntegerWireId}>(`/api/v2/integer/catalog/rail-base-data/vehicles/${encodeURIComponent(vehicleId)}?${params}`,
    {method:'PUT',body:JSON.stringify({fleet_code:fleetCode,home,expected_fleet_code:expectedFleetCode,expected_home_org_id:expectedHomeOrgId,operating_scope:operatingScope,expected_operating_scope:expectedOperatingScope}),coalesce:false})
}
export function addVehicleMrAssignment(scope:RailPlacementScope,value:{vehicle_id:string;device_id:string;address_id:string;role:'PRIMARY'|'BACKUP';expected_address:string;effective_from:string}){
  const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
  return apiRequest<RailBaseData&{assignment_id:IntegerWireId}>(`/api/v2/integer/catalog/rail-base-data/vehicle-assignments?${params}`,
    {method:'POST',body:JSON.stringify(value),coalesce:false})
}
export function closeVehicleMrAssignment(scope:RailPlacementScope,assignmentId:string,expectedEffectiveUntil:string|null,effectiveUntil:string){
  const params=new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
  return apiRequest<RailBaseData>(`/api/v2/integer/catalog/rail-base-data/vehicle-assignments/${encodeURIComponent(assignmentId)}?${params}`,
    {method:'PUT',body:JSON.stringify({expected_effective_until:expectedEffectiveUntil,effective_until:effectiveUntil}),coalesce:false})
}
