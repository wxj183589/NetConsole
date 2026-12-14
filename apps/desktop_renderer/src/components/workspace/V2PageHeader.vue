<script setup lang="ts">
withDefaults(defineProps<{
  title: string
  description?: string
  eyebrow?: string
  mode?: string
  modeType?: 'primary' | 'success' | 'warning' | 'danger' | 'info'
}>(), {
  description: '',
  eyebrow: '',
  mode: '',
  modeType: 'info',
})
</script>

<template>
  <header class="v2-page-header">
    <div class="v2-page-header__copy">
      <p v-if="eyebrow" class="v2-page-header__eyebrow">{{ eyebrow }}</p>
      <h1>{{ title }}</h1>
      <p v-if="description" class="v2-page-header__description">{{ description }}</p>
    </div>
    <div class="v2-page-header__actions">
      <el-tag v-if="mode" size="small" effect="plain" :type="modeType">{{ mode }}</el-tag>
      <slot name="actions" />
    </div>
  </header>
</template>

<style scoped>
.v2-page-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-width: 0; min-height: 32px; }
.v2-page-header__copy { min-width: 0; }
.v2-page-header__eyebrow { margin: 0 0 2px; color: var(--nc-primary); font-size: var(--nc-font-size-xs); font-weight: 700; letter-spacing: .08em; text-transform: uppercase; }
.v2-page-header h1 { margin: 0; color: var(--nc-text-primary); font-size: 18px; line-height: 24px; }
.v2-page-header__description { margin: 2px 0 0; color: var(--nc-text-secondary); font-size: 12px; }
.v2-page-header__actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; min-width: 0; flex: 0 0 auto; }
@media (max-width: 760px) { .v2-page-header { align-items: flex-start; flex-direction: column; } .v2-page-header__actions { justify-content: flex-start; flex-wrap: wrap; } }
</style>
