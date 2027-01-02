<script setup lang="ts">
import {ref,watch,onBeforeUnmount,onDeactivated} from 'vue'
import type {FitApCatalogScope} from '../../api/v2FitApCatalog'
import {getFitApManagementAddresses,type FitApManagementAddresses} from '../../api/v2FitApManagementAddresses'
const props=defineProps<{scope:FitApCatalogScope;fitApId:string}>()
const page=ref<FitApManagementAddresses>(),loading=ref(false),error=ref('')
let request:AbortController|undefined
const key=()=>JSON.stringify([props.scope.siteId,props.scope.launchId,props.scope.acId,props.fitApId])
function clear(){request?.abort();request=undefined;page.value=undefined;loading.value=false;error.value=''}
async function load(){
 clear();const current=request=new AbortController(),identity=key();loading.value=true
 try{const result=await getFitApManagementAddresses({...props.scope},props.fitApId,current.signal);if(request===current&&!current.signal.aborted&&key()===identity)page.value=result}
 catch{if(request===current&&!current.signal.aborted&&key()===identity)error.value='管理地址暂不可读取或能力不可用；未知不代表未登记地址。'}
 finally{if(request===current)loading.value=false}
}
watch(key,()=>{void load()},{immediate:true})
onBeforeUnmount(clear);onDeactivated(clear)
</script>
<template>
 <section data-testid="fit-ap-management-addresses" class="management-addresses">
  <h4>独立 FIT-AP 主备管理地址</h4>
  <p>Static 已登记地址，不代表在线或采集授权；不使用 AC 观察 IP 或同号普通设备地址。</p>
  <p v-if="loading" role="status">正在读取管理地址…</p>
  <p v-if="error" role="alert">{{error}}</p>
  <template v-if="page"><p v-if="!page.items.length">尚未登记独立 FIT-AP 管理地址。</p>
   <dl v-else><template v-for="row in page.items" :key="String(row.address_id)"><dt>{{row.role==='PRIMARY'?'主地址':'备地址'}}</dt><dd>{{row.address}}</dd></template></dl>
  </template>
  <button type="button" :disabled="loading" @click="load">刷新管理地址</button>
 </section>
</template>
<style scoped>.management-addresses{min-width:0;overflow-wrap:anywhere}dd{margin-inline-start:1rem}</style>
