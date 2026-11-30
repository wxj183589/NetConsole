<script setup lang="ts">
import { computed, ref } from 'vue'
import { describeTerminalPaste } from './terminalContextActions'
import { t } from '../../i18n/runtime'

const props = defineProps<{ target: string; initialText: string; allowSkip?: boolean }>()
const emit = defineEmits<{ cancel: []; confirm: [text: string, skip: boolean] }>()
const text = ref(props.initialText)
const skip = ref(false)
const summary = computed(() => describeTerminalPaste(text.value))
</script>

<template>
  <el-dialog :model-value="true" append-to-body width="min(720px, 94vw)"
    :title="t('console.paste.title', '确认多行粘贴')" :close-on-click-modal="false"
    @update:model-value="!$event && emit('cancel')">
    <p class="paste-target">{{ target }}</p>
    <textarea v-model="text" class="paste-editor" spellcheck="false" :aria-label="t('console.paste.content', '待粘贴内容')" />
    <div class="paste-summary" aria-live="polite">
      {{ summary.lineCount }} {{ t('console.paste.lines', '行') }} · {{ summary.emptyLineCount }} {{ t('console.paste.empty_lines', '空行') }}
      <strong v-if="summary.hasConfigCommand" class="paste-risk">{{ t('console.paste.risk', '含常见高风险命令特征') }}</strong>
    </div>
    <template #footer>
      <div class="paste-footer">
        <label v-if="allowSkip"><input v-model="skip" type="checkbox"> {{ t('console.paste.skip', '不再提示多行粘贴') }}</label>
        <span class="paste-spacer" />
        <el-button @click="emit('cancel')">{{ t('common.cancel', '取消') }}</el-button>
        <el-button type="primary" :disabled="!text.length" @click="emit('confirm', text, skip)">{{ t('console.context.paste', '粘贴') }}</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.paste-target { margin: 0 0 12px; overflow-wrap: anywhere; }
.paste-editor { box-sizing: border-box; width: 100%; height: min(35vh, 330px); padding: 10px; font-family: var(--nc-font-mono, monospace); color: var(--nc-text-code); background: var(--nc-bg-code); border: 1px solid var(--nc-border); border-radius: 6px; resize: vertical; white-space: pre; }
.paste-summary, .paste-footer { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.paste-summary { margin-top: 8px; }
.paste-risk { color: var(--nc-warning); }
.paste-spacer { flex: 1; }
</style>
