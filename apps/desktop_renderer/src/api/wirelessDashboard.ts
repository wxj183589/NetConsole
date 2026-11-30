import { apiRequest } from './client'
import type {
  WirelessDashboard,
  WirelessDashboardAlerts,
  WirelessDashboardAnalysis,
  WirelessDashboardFreshness,
  WirelessDashboardInfrastructure,
  WirelessDashboardRecentOperations,
  WirelessDashboardSummary,
  WirelessDashboardTrains,
} from '../types/wirelessDashboard'

const root = '/api/rail-transit/wireless-dashboard'

export const getWirelessDashboard = (signal?: AbortSignal): Promise<WirelessDashboard> => apiRequest(root, signal ? { signal } : undefined)
export const getWirelessDashboardSummary = (signal?: AbortSignal): Promise<WirelessDashboardSummary> => apiRequest(`${root}/summary`, signal ? { signal } : undefined)
export const getWirelessDashboardInfrastructure = (signal?: AbortSignal): Promise<WirelessDashboardInfrastructure> => apiRequest(`${root}/infrastructure`, signal ? { signal } : undefined)
export const getWirelessDashboardTrains = (signal?: AbortSignal): Promise<WirelessDashboardTrains> => apiRequest(`${root}/trains`, signal ? { signal } : undefined)
export const getWirelessDashboardAlerts = (signal?: AbortSignal): Promise<WirelessDashboardAlerts> => apiRequest(`${root}/alerts`, signal ? { signal } : undefined)
export const getWirelessDashboardFreshness = (signal?: AbortSignal): Promise<WirelessDashboardFreshness> => apiRequest(`${root}/freshness`, signal ? { signal } : undefined)
export const getWirelessDashboardRecentOperations = (signal?: AbortSignal): Promise<WirelessDashboardRecentOperations> => apiRequest(`${root}/recent-operations`, signal ? { signal } : undefined)
export const getWirelessDashboardAnalysis = (signal?: AbortSignal): Promise<WirelessDashboardAnalysis> => apiRequest(`${root}/analysis`, signal ? { signal } : undefined)
