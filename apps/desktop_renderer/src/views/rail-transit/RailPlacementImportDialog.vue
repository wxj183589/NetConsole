<script setup lang="ts">
import { ref,shallowRef,computed,watch,onBeforeUnmount } from 'vue'
import { ApiRequestError } from '../../api/client'
import { previewRailImport,commitRailImport,type RailPlacementScope,type RailImportPreview } from '../../api/v2RailPlacement'
import { getIntegerRuntimeReady } from '../../api/v2IntegerCatalog'
import { getRuntimeConfig } from '../../platform/runtime'
import { useConfirm } from '../../components/feedback/useConfirm'
const props=defineProps<{modelValue:boolean;scope:RailPlacementScope}>()
const emit=defineEmits<{'update:modelValue':[boolean];created:[number]}>()
const {confirm}=useConfirm()
const header='AP名称\tAP组织\tAC名称\t起点站\t终点站\t方向\n'
const text=ref(header),busy=ref(false),error=ref(''),notice=ref('')
const result=shallowRef<RailImportPreview>()
const snapshot=shallowRef<{scope:RailPlacementScope;text:string;digest:string}>()
let generation=0
function active(scope:RailPlacementScope,stamp:number){
  const current=getRuntimeConfig().integerPersistentReadOnly
  return props.modelValue&&generation===stamp&&props.scope.siteId===scope.siteId&&props.scope.launchId===scope.launchId&&current?.siteId===scope.siteId&&current.launchId===scope.launchId
}
watch(()=>[props.modelValue,props.scope.siteId,props.scope.launchId],()=>{generation++;text.value=header;busy.value=false;result.value=undefined;snapshot.value=undefined;notice.value='';error.value=''})
watch(text,()=>{result.value=undefined;snapshot.value=undefined;notice.value='';error.value=''})
onBeforeUnmount(()=>generation++)
const canCommit=computed(()=>Boolean(snapshot.value&&result.value?.rows.length&&!result.value.errors.length&&!busy.value))
async function preview(){
  const scope={...props.scope},stamp=generation,value=text.value
  if(busy.value||!active(scope,stamp))return
  if(new TextEncoder().encode(value).length>65536){error.value='表格超过64 KiB，请分批';return}
  busy.value=true;error.value='';notice.value='';snapshot.value=undefined;result.value=undefined
  try{
    const data=await previewRailImport(scope,value)
    if(!active(scope,stamp))return
    if(String(data.site_id)!==scope.siteId||data.launch_id!==scope.launchId||!Array.isArray(data.rows)||!Array.isArray(data.errors)||data.rows.length>100)throw Error('工程范围未核实')
    result.value=data
    if(data.rows.length&&!data.errors.length&&typeof data.preview_digest==='string'&&/^[0-9a-f]{64}$/.test(data.preview_digest))snapshot.value={scope,text:value,digest:data.preview_digest}
  }catch(cause){if(active(scope,stamp))error.value=String(cause)}
  finally{if(active(scope,stamp))busy.value=false}
}
async function commit(){
  const saved=snapshot.value,prior=result.value,stamp=generation
  if(!saved||!prior||!canCommit.value||!active(saved.scope,stamp))return
  busy.value=true;error.value='';let dispatched=false
  try{
    if(!await confirm({type:'WARNING',title:'批量确认AP区间工程关联',message:`将预览的 ${prior.rows.length} 条现有AP及已登记区间关联一次性写入？不新增AP、站点、区间，不覆盖其他已有工程关系，任错整批不写入。`+prior.rows.map(r=>`\n${r.ap_name} · ${r.from_station} → ${r.to_station} · ${r.direction}`).join(''),confirmText:'确认工程关联'}))return
    if(!active(saved.scope,stamp)||snapshot.value!==saved)return
    const ready=await getIntegerRuntimeReady()
    if(!active(saved.scope,stamp)||String(ready.site_id)!==saved.scope.siteId||ready.launch_id!==saved.scope.launchId||!ready.rail_placement_edit_enabled)throw Error('工程写入能力失效')
    dispatched=true
    const receipt=await commitRailImport(saved.scope,saved.text,saved.digest)
    if(!active(saved.scope,stamp))return
    if(String(receipt.site_id)!==saved.scope.siteId||receipt.launch_id!==saved.scope.launchId||receipt.rows.length!==prior.rows.length||receipt.rows.some((r,i)=>r.line!==prior.rows[i].line||String(r.device_id)!==String(prior.rows[i].device_id)||String(r.segment_id)!==String(prior.rows[i].segment_id)))throw Error('工程关联回执未核实')
    notice.value=`已独立读回 ${receipt.rows.length} 条工程关联`;snapshot.value=undefined;result.value=undefined;emit('created',receipt.rows.length)
  }catch(cause){if(active(saved.scope,stamp)){
    if(cause instanceof ApiRequestError&&cause.code==='RAIL_IMPORT_REJECTED'&&Array.isArray(cause.details.errors)){
      error.value='工程范围已变化，整批未写入，请重新预览。'
      result.value={...prior,errors:cause.details.errors.filter((e):e is {line:number;message:string}=>Boolean(e&&typeof e==='object'&&typeof e.line==='number'&&typeof e.message==='string')),preview_digest:null}
    }else error.value=(dispatched?'工程关联结果未确认，请刷新核对，不要重复提交。':'未执行写入。')+' '+String(cause)
    if(dispatched)snapshot.value=undefined
  }}finally{if(active(saved.scope,stamp))busy.value=false}
}
</script>
<template>
  <el-dialog :model-value="modelValue" title="AP工程关联表格导入" width="min(960px,95vw)" :close-on-click-modal="false" :close-on-press-escape="false" :show-close="!busy" @update:model-value="(v:boolean)=>!busy&&emit('update:modelValue',v)">
    <p>从已核实工程资料粘贴六列（Tab分隔，保留表头）：AP名称、AP组织、AC名称、起点站、终点站、方向。仅允许关联已登记真实区间；AP组织/AC可在名称唯一时留空，歧义必须补充。最多100条，不生成新设备、站点或区间。</p>
    <el-input v-model="text" data-testid="rail-import-text" type="textarea" :maxlength="65536" :rows="8" :disabled="busy"/>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/><el-alert v-if="notice" :title="notice" type="success" :closable="false"/>
    <template v-if="result"><p>可关联 {{result.rows.length}} 条，错误 {{result.errors.length}} 条。</p><ul><li v-for="(e,i) in result.errors" :key="i">第 {{e.line}} 行：{{e.message}}</li></ul>
      <el-table v-if="result.rows.length" :data="result.rows" max-height="320"><el-table-column prop="line" label="来源行"/><el-table-column prop="ap_name" label="AP名称"/><el-table-column prop="organization" label="实际组织"/><el-table-column prop="controller" label="实际AC"/><el-table-column prop="from_station" label="起点站"/><el-table-column prop="to_station" label="终点站"/><el-table-column prop="direction" label="方向"/><el-table-column prop="existing_count" label="已有其他关联"/></el-table>
    </template>
    <template #footer><el-button :disabled="busy" @click="emit('update:modelValue',false)">关闭</el-button><el-button data-testid="rail-import-preview" :disabled="busy" @click="preview">预览校验</el-button><el-button data-testid="rail-import-confirm" :disabled="!canCommit" type="primary" @click="commit">确认工程关联</el-button></template>
  </el-dialog>
</template>
