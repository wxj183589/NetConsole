export interface OrgNode {
  id: string
  name: string
  kind: string
  parent: string
  history: string
  stage: string
  collecting: boolean
}

export const organization: OrgNode[] = [
  { id:'L07', name:'示范线路 07', kind:'线路', parent:'', history:'试验线 07', stage:'运营', collecting:true },
  { id:'OCC', name:'示范控制中心', kind:'控制中心', parent:'L07', history:'演示 OCC', stage:'运营', collecting:true },
  { id:'S01', name:'云桥站', kind:'正线车站', parent:'L07', history:'工程站 S01', stage:'运营', collecting:true },
  { id:'SW01', name:'SW-YQ-01', kind:'车站交换机', parent:'S01', history:'', stage:'运营', collecting:true },
  { id:'AP01', name:'AP-YQ-01', kind:'FIT-AP', parent:'S01', history:'', stage:'运营', collecting:true },
  { id:'S02', name:'星港站', kind:'正线车站', parent:'L07', history:'工程站 S02', stage:'联调', collecting:true },
  { id:'S03', name:'松源站', kind:'正线车站', parent:'L07', history:'', stage:'建设', collecting:false },
  { id:'D01', name:'星港车辆段', kind:'车辆段', parent:'L07', history:'', stage:'运营', collecting:true },
  { id:'SW02', name:'SW-DEPOT-01', kind:'车辆段交换机', parent:'D01', history:'', stage:'运营', collecting:true },
  { id:'P01', name:'松源停车场', kind:'停车场', parent:'L07', history:'', stage:'联调', collecting:false },
  { id:'T01', name:'0701 编组', kind:'列车', parent:'L07', history:'', stage:'运营', collecting:true },
  { id:'MR01', name:'MR-0701-CT', kind:'车载设备', parent:'T01', history:'', stage:'运营', collecting:true },
]

export const controllers = [
  { id:'AC-01', ip:'192.0.2.10', site:'云桥站', role:'主用', state:'ONLINE' },
  { id:'AC-02', ip:'192.0.2.11', site:'示范控制中心', role:'备用', state:'ONLINE' },
  { id:'AC-03', ip:'192.0.2.12', site:'星港车辆段', role:'独立', state:'WARNING' },
]

export const aps = Array.from({ length: 12 }, (_, i) => {
  const n = i + 1
  const site = i < 6 ? '云桥站' : i < 10 ? '星港站' : '星港车辆段'
  const prefix = i < 6 ? 'YQ' : i < 10 ? 'XG' : 'DP'
  return {
    id: `AP-${prefix}-${String(n).padStart(2, '0')}`, controller: i < 10 ? 'AC-01' : 'AC-03',
    ip: `192.0.2.${100 + n}`, site, group: i < 10 ? 'MAINLINE-5G' : 'DEPOT-5G',
    channel: i % 2 ? 149 : 157, clients: i % 4, state: i === 7 ? 'OFFLINE' : i === 10 ? 'WARNING' : 'ONLINE',
  }
})

export const jobTypes = ['配置收集', '诊断收集', '下发配置', '光衰收集', 'LLDP 收集', '自定义命令参数收集']
export interface Job {
  id: string
  name: string
  scope: string
  state: string
  progress: number
  time: string
  parameters?: string
}
export const history: Job[] = [
  ['配置收集','主线 · 12 台设备','RUNNING', 67,'09:42:08'],
  ['诊断收集','云桥站 · 4 台设备','COMPLETED',100,'09:29:18'],
  ['光衰收集','云桥站 · 8 个端口','COMPLETED',100,'09:24:51'],
  ['LLDP 收集','示范线路 07 · 12 台设备','COMPLETED',100,'09:18:20'],
  ['下发配置','星港站 · 2 台设备','FAILED',50,'09:11:32'],
  ['自定义命令参数收集','0701 编组 · 2 台设备','COMPLETED',100,'09:03:16'],
  ['配置收集','星港车辆段 · 3 台设备','QUEUED',0,'09:43:02'],
].map(([name, scope, state, progress, time], i) => ({
  id: `JOB-${1048 - i}`, name: String(name), scope: String(scope),
  state: String(state), progress: Number(progress), time: String(time),
}))

export const metrics = [
  { key:'RSSI', unit:'dBm', low:-95, high:-40, base:-60, scale:5, description:'接收信号强度，越接近 0 通常越强。' },
  { key:'TxBusy', unit:'%', low:0, high:100, base:35, scale:10, description:'采样窗口内的发送忙占比。' },
  { key:'RxBusy', unit:'%', low:0, high:100, base:45, scale:12, description:'采样窗口内的接收忙占比。' },
  { key:'Retry', unit:'%', low:0, high:50, base:14, scale:5, description:'采样窗口内重传帧占比。' },
  { key:'Noise', unit:'dBm', low:-105, high:-70, base:-94, scale:3, description:'链路采样的背景噪声。' },
  { key:'Rate', unit:'Mbps', low:0, high:400, base:230, scale:45, description:'采样记录的链路速率。' },
]
