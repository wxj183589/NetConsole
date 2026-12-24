<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { Back, Download, Refresh, Close, Upload, FolderAdd } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import SftpFileTable from './SftpFileTable.vue'
import type { TerminalSftpEntry } from '../../api/terminal'
import {listNativeSftp,downloadNativeSftp,revealNativeSftp,uploadNativeSftp,mkdirNativeSftp,renameNativeSftp,deleteNativeSftp,type NativeTerminalScope,type NativeTerminalViewSession} from '../../api/v2NativeTerminal'
const props=defineProps<{scope:NativeTerminalScope;session:NativeTerminalViewSession;closing?:boolean}>()
const emit=defineEmits<{close:[];busy:[value:boolean]}>()
const root=ref(''),path=ref(''),pathInput=ref('')
const downloadReport=ref<Array<{name:string;remotePath:string;receipt?:string;status:'pending'|'saved'|'cancelled'|'exists'|'failed'|'unconfirmed'}>>([])
const MAX_DOWNLOAD_FILES=16
const entries=ref<TerminalSftpEntry[]>([]),selected=ref<string[]>([])
const search=ref(''),fileType=ref('all'),showHidden=ref(false),loading=ref(false),saving=ref(false),uploading=ref(false),creating=ref(false),renaming=ref(false),deleting=ref(false),error=ref(''),notice=ref('')
let request:AbortController|undefined
let disposed=false
let scopeRevision=0
const busy=computed(()=>loading.value||saving.value||uploading.value||creating.value||renaming.value||deleting.value)
watch(busy,value=>emit('busy',value),{flush:'sync'})
const filtered=computed(()=>entries.value.filter(item=>(showHidden.value||!item.name.startsWith('.'))
  &&(fileType.value==='all'||item.file_type===fileType.value)&&item.name.toLowerCase().includes(search.value.trim().toLowerCase())))
const selectedFiles=computed(()=>selected.value.map(remote=>filtered.value.find(item=>item.remote_path===remote&&item.file_type==='file'))
  .filter((item):item is TerminalSftpEntry=>item!==undefined))
const selectedFile=computed(()=>selectedFiles.value.length===1&&selected.value.length===1?selectedFiles.value[0]:undefined)
function withinDownloadLimit(file:TerminalSftpEntry){
  return typeof file.size==='number'&&Number.isSafeInteger(file.size)&&file.size>=0&&file.size<=16*1024*1024
}
const eligible=computed(()=>selectedFiles.value.length===selected.value.length&&selectedFiles.value.length>0
  &&selectedFiles.value.length<=MAX_DOWNLOAD_FILES&&selectedFiles.value.every(withinDownloadLimit))
watch(filtered,visible=>{
  if(busy.value)return
  selected.value=selected.value.filter(remote=>visible.some(item=>item.remote_path===remote&&item.file_type==='file'))
},{flush:'sync'})
const scopeKey=computed(()=>JSON.stringify([props.scope.siteId,props.scope.launchId,props.session.session_handle]))
watch(scopeKey,()=>{
  scopeRevision++
  request?.abort();request=undefined;loading.value=false
  entries.value=[];selected.value=[];downloadReport.value=[];root.value=path.value=pathInput.value='';error.value=notice.value=''
},{flush:'sync'})
function formatBytes(size:number){return size>=1024*1024?`${(size/1024/1024).toFixed(1)} MiB`:size>=1024?`${(size/1024).toFixed(1)} KiB`:`${size} B`}
async function refresh(target=pathInput.value,afterUpload=false){
  if(props.closing||saving.value||(uploading.value&&!afterUpload))return
  request?.abort()
  const call=request=new AbortController()
  loading.value=true;error.value='';downloadReport.value=[]
  try{
    const result=await listNativeSftp(props.scope,props.session.session_handle,target,call.signal)
    if(disposed||call.signal.aborted||request!==call)return
    root.value=result.root_path;path.value=result.path;pathInput.value=result.path;entries.value=result.items;selected.value=[]
  }catch{
    if(disposed||call.signal.aborted||request!==call)return
    if(afterUpload){entries.value=[];selected.value=[]}
    error.value='远程目录读取失败、超出范围或超过数量限制'
  }
  finally{if(request===call)loading.value=false}
}
function parent(){if(!busy.value&&!props.closing&&path.value!==root.value){const next=path.value.slice(0,path.value.lastIndexOf('/'))||'/';void refresh(next)}}
function toggle(row:TerminalSftpEntry,checked:boolean){
  if(busy.value||props.closing||!filtered.value.some(item=>item.remote_path===row.remote_path&&item.file_type==='file'))return
  if(!checked){selected.value=selected.value.filter(remote=>remote!==row.remote_path);return}
  if(selected.value.includes(row.remote_path))return
  if(selected.value.length>=MAX_DOWNLOAD_FILES){error.value='每批最多选择16个文件，请先完成当前选择。';return}
  selected.value=[...selected.value,row.remote_path]
}
function open(row:TerminalSftpEntry){if(row.is_dir&&!busy.value&&!props.closing)void refresh(row.remote_path)}
async function download(){
  if(!eligible.value||busy.value||props.closing)return
  const files=selectedFiles.value.map(file=>({name:file.name,remotePath:file.remote_path,status:'pending' as const}))
  const scope={...props.scope},handle=props.session.session_handle,directory=path.value,key=scopeKey.value
  const current=()=>!disposed&&!props.closing&&scopeKey.value===key&&path.value===directory
  downloadReport.value=files
  saving.value=true;notice.value='';error.value=''
  try{
    for(let index=0;index<files.length;index++){
      if(!current())return
      const file=files[index]!
      let result:'saved'|'cancelled'|'exists'|'failed'|'unconfirmed'
      let receipt:string|undefined
      try{const saved=await downloadNativeSftp(scope,handle,file.remotePath);result=saved.status;receipt=saved.receipt}
      catch{result='unconfirmed'}
      if(!current())return
      downloadReport.value[index]={...file,status:result,receipt}
      if(result==='saved'){
        selected.value=selected.value.filter(remote=>remote!==file.remotePath)
        continue
      }
      if(result==='exists')error.value='目的文件已存在，请选择新文件名'
      else if(result==='failed')error.value='下载或完整性校验失败，未覆盖原件'
      else if(result==='unconfirmed')error.value='文件保存未确认，请核对本地文件后重试'
      else notice.value='已取消本次保存'
      // A cancelled picker or an unresolved error never starts the next file.
      // Saved files are removed from selection; only the exact unsaved choices
      // can be retried by the user, and each still needs a native Save dialog.
      return
    }
    if(current())notice.value=files.length===1?'文件校验并保存成功':`所选 ${files.length} 个文件已逐个校验并保存成功`
  }finally{
    saving.value=false
  }
}
async function reveal(receipt:string|undefined){
  if(!receipt||busy.value||props.closing||!downloadReport.value.some(item=>item.status==='saved'&&item.receipt===receipt))return
  const current=scopeKey.value,revision=scopeRevision,scope={...props.scope},handle=props.session.session_handle
  saving.value=true
  try {
    if(!await revealNativeSftp(scope,handle,receipt)&&!disposed&&scopeKey.value===current&&scopeRevision===revision)error.value='本次保存文件已移动或不可定位，请在原保存位置核对。'
  }catch{if(!disposed&&scopeKey.value===current&&scopeRevision===revision)error.value='无法定位本次保存文件。'}
  finally{saving.value=false}
}
const downloadStatusLabels={pending:'未开始',saved:'已校验保存',cancelled:'已取消',exists:'目标已存在',failed:'失败',unconfirmed:'保存未确认'}
async function upload(){
  if(!path.value||busy.value||props.closing)return
  const directory=path.value,scope={...props.scope},handle=props.session.session_handle,key=scopeKey.value,revision=scopeRevision
  const current=()=>!disposed&&!props.closing&&scopeRevision===revision&&scopeKey.value===key&&path.value===directory
  uploading.value=true;notice.value='';error.value=''
  try {
    const result=await uploadNativeSftp(scope,handle,directory)
    if(!current())return
    if(result==='uploaded'){
      // Keep the busy guard through the exact original directory readback.
      // The native upload integrity receipt is distinct from directory visibility.
      await refresh(directory,true)
      if(current())notice.value=error.value?'远程新文件已上传并校验，目录尚未读回，请刷新核对。':'远程新文件已上传并校验'
    }else if(result==='exists')error.value='远程目标已存在，没有覆盖。'
    else if(result==='unconfirmed')error.value='上传未确认。远程可能存在不完整的新文件，请核对后再操作。'
    else if(result==='failed')error.value='上传条件未确认，未开始写入。'
    else if(result==='cancelled')notice.value='已取消上传'
  }catch{if(current())error.value='上传状态未确认，请核对远程文件。'}
  finally{uploading.value=false}
}
async function mkdir(){
  if(!path.value||busy.value||props.closing)return
  const directory=path.value,scope={...props.scope},handle=props.session.session_handle
  creating.value=true;notice.value='';error.value=''
  try{
    const choice=await ElMessageBox.prompt('输入单个新目录名称','新建目录',{inputValidator:value=>
      Boolean(value&&!value.startsWith('.')&&!/[\/\\\p{Cc}\p{Cf}]/u.test(value)&&new TextEncoder().encode(value).length<=255)||'请输入单个有效目录名称'})
    if(disposed||path.value!==directory||props.scope.siteId!==scope.siteId||props.scope.launchId!==scope.launchId||props.session.session_handle!==handle)return
    const result=await mkdirNativeSftp(scope,handle,directory,choice.value)
    if(disposed)return
    if(result==='created'){
      if(path.value===directory)await refresh(directory)
      if(!disposed)notice.value='远程新目录已创建并确认'
    }else if(result==='exists')error.value='目标已存在，没有覆盖。'
    else if(result==='unconfirmed')error.value='目录创建未确认，请先刷新核对；不会自动重复或清理。'
    else if(result==='failed')error.value='新建目录条件未确认。'
  }catch(reason){if(!disposed&&reason!=='cancel'&&reason!=='close')error.value='新建目录状态未确认，请核对远程目录。'}
  finally{creating.value=false}
}
async function rename(){
  const file=selectedFile.value
  if(!file)return
  if(!path.value||busy.value||props.closing)return
  const directory=path.value,scope={...props.scope},handle=props.session.session_handle
  renaming.value=true;notice.value='';error.value=''
  try{
    const choice=await ElMessageBox.prompt('输入单个新文件名称','改名文件',{inputValidator:value=>
      Boolean(value&&!value.startsWith('.')&&!/[\/\\\p{Cc}\p{Cf}]/u.test(value)&&new TextEncoder().encode(value).length<=255)||'请输入单个有效文件名称'})
    if(disposed||props.closing||selectedFile.value?.remote_path!==file.remote_path||path.value!==directory||props.scope.siteId!==scope.siteId||props.scope.launchId!==scope.launchId||props.session.session_handle!==handle)return
    const result=await renameNativeSftp(scope,handle,file.remote_path,choice.value)
    if(disposed||props.scope.siteId!==scope.siteId||props.scope.launchId!==scope.launchId||props.session.session_handle!==handle)return
    if(result==='renamed'){
      if(path.value===directory)await refresh(directory)
      if(!disposed)notice.value='远程文件已改名并确认'
    }else if(result==='exists')error.value='目标已存在，没有覆盖。'
    else if(result==='unconfirmed')error.value='文件改名未确认，请先刷新核对；不会自动重复或清理。'
    else if(result==='failed')error.value='改名条件未确认。'
  }catch(reason){if(!disposed&&reason!=='cancel'&&reason!=='close')error.value='改名状态未确认，请核对远程文件。'}
  finally{renaming.value=false}
}
async function deleteSelected(){
  const file=selectedFile.value
  if(!file)return
  if(!path.value||busy.value||props.closing)return
  const directory=path.value,scope={...props.scope},handle=props.session.session_handle
  deleting.value=true;notice.value='';error.value=''
  try{
    if(disposed||props.closing||selectedFile.value?.remote_path!==file.remote_path||path.value!==directory||props.scope.siteId!==scope.siteId||props.scope.launchId!==scope.launchId||props.session.session_handle!==handle)return
    const result=await deleteNativeSftp(scope,handle,file.remote_path)
    if(disposed||props.scope.siteId!==scope.siteId||props.scope.launchId!==scope.launchId||props.session.session_handle!==handle)return
    if(result==='deleted'){
      if(path.value===directory)await refresh(directory)
      if(!disposed)notice.value='远程文件已删除并确认'
    }else if(result==='unconfirmed')error.value='文件删除未确认，请先刷新核对；不会自动重复或清理。'
    else if(result==='failed')error.value='删除条件未确认。'
  }catch(reason){if(!disposed&&reason!=='cancel'&&reason!=='close')error.value='删除状态未确认，请核对远程文件。'}
  finally{deleting.value=false}
}
onMounted(()=>void refresh(''))
onBeforeUnmount(()=>{disposed=true;request?.abort()})
</script>
<template>
  <section class="sftp-panel" aria-label="SFTP 远程文件">
    <header class="sftp-header"><strong>SFTP · {{session.deviceName}} · {{session.address}}</strong><el-button link aria-label="关闭文件面板" :disabled="busy||closing" @click="emit('close')"><Close/></el-button></header>
    <div class="sftp-toolbar"><el-button title="上级目录" :disabled="path===root||busy||closing" @click="parent"><Back/></el-button><el-input v-model="pathInput" aria-label="远程路径"  :disabled="busy||closing" @keyup.enter="refresh()"/><el-button title="刷新"  :disabled="busy||closing" @click="refresh()"><Refresh/></el-button></div>
    <div class="sftp-actions"><el-button :loading="saving" :disabled="!eligible||busy||closing" @click="download"><Download/>下载选中文件</el-button><el-button :loading="uploading" :disabled="!path||busy||closing" @click="upload"><Upload/>上传新文件</el-button><el-button :loading="creating" :disabled="!path||busy||closing" @click="mkdir"><FolderAdd/>新建目录</el-button><el-button :loading="renaming" :disabled="!selectedFile||busy||closing" @click="rename">改名选中文件</el-button><el-button type="danger" :loading="deleting" :disabled="!selectedFile||busy||closing" @click="deleteSelected">删除选中文件</el-button><small>可选最多16个文件逐个下载，每个文件均需选择保存位置，单文件读写 ≤16 MiB；取消或失败停止后续。上传、新建目录、改名和删除需明确确认；禁止覆盖，仅支持删除单文件。</small></div>
    <div class="sftp-toolbar"><el-input v-model="search" placeholder="文件名搜索" clearable :disabled="busy||closing"/><select v-model="fileType" aria-label="文件类型" :disabled="busy||closing"><option value="all">全部</option><option value="directory">目录</option><option value="file">文件</option></select><label><input v-model="showHidden" type="checkbox" :disabled="busy||closing"/>隐藏文件</label></div>
    <SftpFileTable :entries="filtered" :selected="selected" :loading="loading" :selection-disabled="busy||closing" :files-only-selection="true" :format-bytes="formatBytes" @select="toggle" @open="open" />
    <small>{{filtered.length}} 项 · 已选 {{selected.length}} 个文件</small><p v-if="error" role="alert">{{error}}</p><p v-if="notice" role="status">{{notice}}</p>
    <div v-if="downloadReport.length" aria-label="逐文件保存结果" class="download-results">
      <p>已确认保存 {{downloadReport.filter(item=>item.status==='saved').length}} / {{downloadReport.length}}；尚未开始 {{downloadReport.filter(item=>item.status==='pending').length}}。</p>
      <ul><li v-for="item in downloadReport" :key="item.remotePath">{{item.name}} · {{downloadStatusLabels[item.status]}} <el-button v-if="item.status==='saved'&&item.receipt" :disabled="busy||closing" @click="reveal(item.receipt)">所在目录</el-button></li></ul>
    </div>
  </section>
</template>
<style scoped>
.sftp-panel {display:flex;flex-direction:column;gap:8px;min-height:0;height:100%;padding:10px;overflow:hidden;background:var(--nc-bg-panel);}
.sftp-header,.sftp-toolbar,.sftp-actions {display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.sftp-header{justify-content:space-between}.sftp-toolbar .el-input{flex:1;min-width:120px}
.download-results {max-height:128px;overflow:auto}.download-results p,.download-results ul{margin:4px 0}.sftp-actions small{color:var(--nc-text-secondary)}
</style>
