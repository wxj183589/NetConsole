<script setup lang="ts">
import { computed } from 'vue'
import type { InventoryDevice } from '../../api/v2DeviceInventory'
import { useDeviceInventoryWrite } from '../devices/useDeviceInventoryWrite'

const props = defineProps<{ siteId: string; launchId: string; device: InventoryDevice; reload: (expectedName: string) => Promise<boolean> }>()
// The existing writer owns capability refresh, optimistic baseline, independent
// readback, scope invalidation and uncertain-write feedback. No FIT entity writes.
const scope = {
  get expectedSiteId() { return props.siteId },
  get expectedLaunchId() { return props.launchId },
}
const { capability, busy, visible, form, editorLoading, permitted, state, openEdit, save } = useDeviceInventoryWrite(scope, () => props.reload(form.name.trim()))
const ordinaryAc = computed(() => props.device.kind === 'ac' && !props.device.retired)
</script>

<template>
  <section v-if="ordinaryAc" aria-label="AC 名称编辑">
    <el-button v-if="!visible" :disabled="!capability.update || busy" @click="openEdit(device)">编辑 AC 名称</el-button>
    <form v-else @submit.prevent="ordinaryAc && form.kind === 'ac' && save()">
      <label :for="'ac-name-' + device.device_id">AC 名称</label>
      <el-input :id="'ac-name-' + device.device_id" v-model="form.name" maxlength="255" :disabled="busy || editorLoading" />
      <el-button native-type="submit" :disabled="busy || !permitted" :loading="busy">保存名称</el-button>
      <el-button :disabled="busy" @click="visible = false">取消</el-button>
    </form>
    <p v-if="state" role="alert">{{ state }}</p>
  </section>
</template>
