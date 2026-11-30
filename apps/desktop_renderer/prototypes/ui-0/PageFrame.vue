<script setup lang="ts">
import { Close, Fold } from '@element-plus/icons-vue'
defineProps<{ panel: string; context: string }>()
defineEmits<{ panel: [value: string] }>()
</script>

<template>
  <div class="page-frame" :class="'context-' + panel">
    <main class="main-area"><slot /></main>
    <aside v-if="panel !== 'closed'" class="context" :aria-label="context">
      <div v-if="panel === 'open'" class="context-head">
        <strong>{{ context }}</strong>
        <button class="icon-button" aria-label="收缩上下文" title="收缩上下文" @click="$emit('panel','compact')"><Fold /></button>
        <button class="icon-button" aria-label="关闭上下文" title="关闭上下文" @click="$emit('panel','closed')"><Close /></button>
      </div>
      <button v-else class="context-reopen button" @click="$emit('panel','open')">展开上下文</button>
      <div v-if="panel === 'open'" class="context-body"><slot name="detail" /></div>
    </aside>
  </div>
</template>
