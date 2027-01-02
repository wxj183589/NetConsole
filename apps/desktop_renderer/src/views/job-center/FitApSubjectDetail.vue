<script setup lang="ts">
import {ref,watch,onBeforeUnmount,onDeactivated} from 'vue'
import {readFitApSubjects,type FitApSubjectScope,type FitApSubjectPage} from '../../api/v2FitApSubjects'
import type {IntegerWireId} from '../../api/v2IntegerCatalog'
const props=defineProps<{siteId:string;launchId:string;taskId:string;sessionId:string}>()
const acId=ref(''),fitApId=ref(''),kind=ref(''),domain=ref<'tasks'|'history'>('history')
const page=ref<FitApSubjectPage>(),loading=ref(false),error=ref('')
let request:AbortController|undefined
const key=()=>JSON.stringify([props.siteId,props.launchId,props.taskId,props.sessionId,acId.value,fitApId.value,kind.value,domain.value])
function clear(){request?.abort();request=undefined;page.value=undefined;loading.value=false;error.value=''}
async function load(after?:IntegerWireId){
 request?.abort();const current=request=new AbortController(),identity=key()
 const scope:FitApSubjectScope={siteId:props.siteId,launchId:props.launchId,taskId:props.taskId,sessionId:props.sessionId,acId:acId.value,fitApId:fitApId.value,observationKind:kind.value,domain:domain.value}
 page.value=undefined;error.value='';loading.value=true
 try{const result=await readFitApSubjects(scope,current.signal,after);if(request===current&&!current.signal.aborted&&key()===identity)page.value=result}
 catch{if(request===current&&!current.signal.aborted)error.value='主体记录暂不可用或范围无效；未知不代表没有记录。'}
 finally{if(request===current)loading.value=false}
}
watch(key,clear)
onBeforeUnmount(clear);onDeactivated(clear)
</script>
<template>
 <details class="fit-subject-detail"><summary>FIT-AP 任务／历史主体详情</summary>
  <p>Task {{taskId}} · Session {{sessionId}}。仅按记录原 AC＋FIT-AP 精确查询，不以当前归属替换；不能从普通设备 ID 推断 AP。</p>
  <form @submit.prevent="load()">
   <label>记录原 AC ID<input v-model="acId" inputmode="numeric" required aria-label="记录原 AC ID"></label>
   <label>FIT-AP ID<input v-model="fitApId" inputmode="numeric" required aria-label="FIT-AP ID"></label>
   <label>观测类型<input v-model="kind" maxlength="64" required aria-label="观测类型"></label>
   <label>记录库<select v-model="domain" aria-label="记录库"><option value="tasks">Tasks 任务主体</option><option value="history">History 历史主体</option></select></label>
   <button type="submit" :disabled="loading">查询主体</button>
  </form>
  <p v-if="loading" role="status">正在读取主体记录…</p><p v-if="error" role="alert">{{error}}</p>
  <section v-if="page" aria-label="主体查询结果">
   <p>记录原 AC {{page.ac_id}} · FIT-AP {{page.fit_ap_id}} · {{page.domain}} · {{page.observation_kind}}</p>
   <p v-if="!page.items.length">本页无匹配的已登记主体；不代表没有采集或当前离线。</p>
   <ul v-else><li v-for="item in page.items" :key="String(item.observation_ordinal)">观测序号 {{item.observation_ordinal}}<code v-if="item.raw_receipt_sha256">Raw receipt {{item.raw_receipt_sha256}}</code></li></ul>
   <button v-if="page.next_after_ordinal!==null" type="button" @click="load(page.next_after_ordinal)">下一页主体</button>
  </section>
 </details>
</template>
<style scoped>
.fit-subject-detail{min-width:0;max-width:100%;overflow-wrap:anywhere;margin-block:.5rem}summary{cursor:pointer}form{display:flex;flex-wrap:wrap;gap:.6rem;align-items:end}label{display:flex;flex-direction:column;min-width:0;flex:1 1 9rem}input,select{box-sizing:border-box;width:100%;min-width:0;padding:.35rem}code{display:block;white-space:normal;overflow-wrap:anywhere}ul{padding-inline-start:1.2rem}button{white-space:normal}
</style>
