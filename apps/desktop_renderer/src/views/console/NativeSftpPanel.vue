<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { Back, Download, Refresh, Close, Upload, FolderAdd } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import SftpFileTable from './SftpFileTable.vue'
import type { TerminalSftpEntry } from '../../api/terminal'
import {listNativeSftp,downloadNativeSftp,uploadNativeSftp,mkdirNativeSftp,renameNativeSftp,deleteNativeSftp,type NativeTerminalScope,type NativeTerminalViewSession} from '../../api/v2NativeTerminal'
const props=defineProps<{scope:NativeTerminalScope;session:NativeTerminalViewSession;closing?:boolean}>()
const emit=defineEmits<{close:[];busy:[value:boolean]}>()
const root=ref(''),path=ref(''),pathInput=ref('')
const entries=ref<TerminalSftpEntry[]>([]),selected=ref<string[]>([])
const search=ref(''),fileType=ref('all'),showHidden=ref(false),loading=ref(false),saving=ref(false),uploading=ref(false),creating=ref(false),renaming=ref(false),deleting=ref(false),error=ref(''),notice=ref('')
let request:AbortController|undefined
let disposed=false
const busy=computed(()=>loading.value||saving.value||uploading.value||creating.value||renaming.value||deleting.value)
watch(busy,value=>emit('busy',value),{flush:'sync'})
const filtered=computed(()=>entries.value.filter(item=>(showHidden.value||!item.name.startsWith('.'))
  &&(fileType.value==='all'||item.file_type===fileType.value)&&item.name.toLowerCase().includes(search.value.trim().toLowerCase())))
const selectedFile=computed(()=>entries.value.find(item=>selected.value.length===1&&selected.value[0]===item.remote_path&&item.file_type==='file'))
const eligible=computed(()=>selectedFile.value!==undefined&&Number(selectedFile.value.size)<=16*1024*1024)
function formatBytes(size:number){return size>=1024*1024?`${(size/1024/1024).toFixed(1)} MiB`:size>=1024?`${(size/1024).toFixed(1)} KiB`:`${size} B`}
async function refresh(target=pathInput.value){
  if(props.closing||saving.value||uploading.value)return
  request?.abort()
  const call=request=new AbortController()
  loading.value=true;error.value=''
  try{
    const result=await listNativeSftp(props.scope,props.session.session_handle,target,call.signal)
    if(disposed||call.signal.aborted||request!==call)return
    root.value=result.root_path;path.value=result.path;pathInput.value=result.path;entries.value=result.items;selected.value=[]
  }catch{if(!call.signal.aborted)error.value='远程目录读取失败、超出范围或超过数量限制'}
  finally{if(request===call)loading.value=false}
}
function parent(){if(!busy.value&&!props.closing&&path.value!==root.value){const next=path.value.slice(0,path.value.lastIndexOf('/'))||'/';void refresh(next)}}
function toggle(row:TerminalSftpEntry,checked:boolean){if(busy.value||props.closing)return;selected.value=checked?[row.remote_path]:[]}
function open(row:TerminalSftpEntry){if(row.is_dir&&!busy.value&&!props.closing)void refresh(row.remote_path)}
async function download(){
  const file=selectedFile.value
  if(!file||!eligible.value||busy.value||props.closing)return
  saving.value=true;notice.value='';error.value=''
  try{
    const result=await downloadNativeSftp(props.scope,props.session.session_handle,file.remote_path)
    if(disposed)return
    if(result==='saved')notice.value='文件校验并保存成功'
    else if(result==='exists')error.value='目的文件已存在，请选择新文件名'
    else if(result==='failed')error.value='下载或完整性校验失败，未覆盖原件'
  }catch{if(!disposed)error.value='文件保存未确认'}
  finally{saving.value=false}
}
async function upload(){
  if(!path.value||busy.value||props.closing)return
  uploading.value=true;notice.value='';error.value=''
  const directory=path.value
  try {
    const result=await uploadNativeSftp(props.scope,props.session.session_handle,directory)
    if(disposed)return
    if(result==='uploaded'){
      if(path.value===directory)await refresh(directory)
      if(!disposed)notice.value='远程新文件已上传并校验'
    }else if(result==='exists')error.value='远程目标已存在，没有覆盖。'
    else if(result==='unconfirmed')error.value='上传未确认。远程可能存在不完整的新文件，请核对后再操作。'
    else if(result==='failed')error.value='上传条件未确认，未开始写入。'
  }catch{if(!disposed)error.value='上传状态未确认，请核对远程文件。'}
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
    <div class="sftp-actions"><el-button :loading="saving" :disabled="!eligible||busy||closing" @click="download"><Download/>下载选中文件</el-button><el-button :loading="uploading" :disabled="!path||busy||closing" @click="upload"><Upload/>上传新文件</el-button><el-button :loading="creating" :disabled="!path||busy||closing" @click="mkdir"><FolderAdd/>新建目录</el-button><el-button :loading="renaming" :disabled="!selectedFile||busy||closing" @click="rename">改名选中文件</el-button><el-button type="danger" :loading="deleting" :disabled="!selectedFile||busy||closing" @click="deleteSelected">删除选中文件</el-button><small>单文件读写 ≤16 MiB；上传、新建目录、改名和删除需明确确认；禁止覆盖，仅支持删除单文件。</small></div>
    <div class="sftp-toolbar"><el-input v-model="search" placeholder="文件名搜索" clearable/><select v-model="fileType" aria-label="文件类型"><option value="all">全部</option><option value="directory">目录</option><option value="file">文件</option></select><label><input v-model="showHidden" type="checkbox"/>隐藏文件</label></div>
    <SftpFileTable :entries="filtered" :selected="selected" :loading="loading" :format-bytes="formatBytes" @select="toggle" @open="open" />
    <small>{{filtered.length}} 项</small><p v-if="error" role="alert">{{error}}</p><p v-if="notice" role="status">{{notice}}</p>
  </section>
</template>
<style scoped>
.sftp-panel {display:flex;flex-direction:column;gap:8px;min-height:0;height:100%;padding:10px;overflow:hidden;background:var(--nc-bg-panel);}
.sftp-header,.sftp-toolbar,.sftp-actions {display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.sftp-header{justify-content:space-between}.sftp-toolbar .el-input{flex:1;min-width:120px}.sftp-actions small{color:var(--nc-text-secondary)}
</style>
