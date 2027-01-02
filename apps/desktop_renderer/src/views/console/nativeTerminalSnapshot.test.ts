import {expect,it} from 'vitest'
import {terminalBufferSnapshot} from './nativeTerminalSnapshot'
function buffer(lines:string[]){return {length:lines.length,getLine:(index:number)=>({translateToString:()=>lines[index]})}}
it('preserves displayed Unicode cells and blank lines but not control sequences',()=>{
  expect(terminalBufferSnapshot(buffer(['设备', '', 'ok\x1b\x00']))).toEqual({text:'设备\n\nok',truncated:false})
})
it('keeps whole trailing lines under UTF-8 and row caps, explicitly marks truncation',()=>{
  expect(terminalBufferSnapshot(buffer(['old','中','末']),7)).toEqual({text:'中\n末',truncated:true})
  expect(terminalBufferSnapshot(buffer(['old','new']),100,1)).toEqual({text:'new',truncated:true})
})
