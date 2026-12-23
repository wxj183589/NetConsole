<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { Back, Download, Refresh, Close, Upload } from '@element-plus/icons-vue'
import SftpFileTable from './SftpFileTable.vue'
import type { TerminalSftpEntry } from '../../api/terminal'
import {listNativeSftp,downloadNativeSftp,uploadNativeSftp,type NativeTerminalScope,type NativeTerminalViewSession} from '../../api/v2NativeTerminal'
const props=defineProps<{scope:NativeTerminalScope;session:NativeTerminalViewSession}>()
const emit=defineEmits<{close:[]}>()
const root=ref(''),path=ref(''),pathInput=ref('')
const entries=ref<TerminalSftpEntry[]>([]),selected=ref<string[]>([])
const search=ref(''),fileType=ref('all'),showHidden=ref(false),loading=ref(false),saving=ref(false),uploading=ref(false),error=ref(''),notice=ref('')
let request:AbortController|undefined
let disposed=false
const filtered=computed(()=>entries.value.filter(item=>(showHidden.value||!item.name.startsWith('.'))
  &&(fileType.value==='all'||item.file_type===fileType.value)&&item.name.toLowerCase().includes(search.value.trim().toLowerCase())))
const selectedFile=computed(()=>entries.value.find(item=>selected.value.length===1&&selected.value[0]===item.remote_path&&item.file_type==='file'))
const eligible=computed(()=>selectedFile.value!==undefined&&Number(selectedFile.value.size)<=16*1024*1024)
function formatBytes(size:number){return size>=1024*1024?`${(size/1024/1024).toFixed(1)} MiB`:size>=1024?`${(size/1024).toFixed(1)} KiB`:`${size} B`}
async function refresh(target=pathInput.value){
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
function parent(){if(path.value!==root.value){const next=path.value.slice(0,path.value.lastIndexOf('/'))||'/';void refresh(next)}}
function toggle(row:TerminalSftpEntry,checked:boolean){selected.value=checked?[row.remote_path]:[]}
function open(row:TerminalSftpEntry){if(row.is_dir)void refresh(row.remote_path)}
async function download(){
  const file=selectedFile.value
  if(!file||!eligible.value||saving.value)return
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
  if(!path.value||loading.value||saving.value||uploading.value)return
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
onMounted(()=>void refresh(''))
onBeforeUnmount(()=>{disposed=true;request?.abort()})
</script>
<template>
  <section class="sftp-panel" aria-label="SFTP 远程文件">
    <header class="sftp-header"><strong>SFTP · {{session.deviceName}} · {{session.address}}</strong><el-button link aria-label="关闭文件面板" @click="emit('close')"><Close/></el-button></header>
    <div class="sftp-toolbar"><el-button title="上级目录" :disabled="path===root||loading" @click="parent"><Back/></el-button><el-input v-model="pathInput" aria-label="远程路径" @keyup.enter="refresh()"/><el-button title="刷新" @click="refresh()"><Refresh/></el-button></div>
    <div class="sftp-actions"><el-button :loading="saving" :disabled="!eligible||uploading" @click="download"><Download/>下载选中文件</el-button><el-button :loading="uploading" :disabled="!path||loading||saving" @click="upload"><Upload/>上传新文件</el-button><small>单文件读写 ≤16 MiB；上传需要单独确认，禁止覆盖。改名和删除尚未接管。</small></div>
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
