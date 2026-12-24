<script setup lang="ts">
import type { TerminalSftpEntry } from '../../api/terminal'
defineProps<{
  entries: TerminalSftpEntry[]
  selected: string[]
  loading: boolean
  formatBytes: (size:number)=>string
  canDrag?: boolean
  canDrop?: boolean
  selectionDisabled?:boolean
  filesOnlySelection?:boolean
}>()
const emit=defineEmits<{
  select:[row:TerminalSftpEntry,checked:boolean]
  open:[row:TerminalSftpEntry]
  context:[row:TerminalSftpEntry,column:unknown,event:MouseEvent]
  drop:[event:DragEvent]
  drag:[event:DragEvent]
}>()
</script>
<template>
  <el-table v-loading="loading" :data="entries" height="100%" class="sftp-files" empty-text="目录为空或无匹配项目"
    @dragover.prevent @drop.prevent="canDrop && emit('drop',$event)" @row-dblclick="emit('open',$event)"
    @row-contextmenu="(row:TerminalSftpEntry,column:unknown,event:MouseEvent)=>emit('context',row,column,event)">
    <el-table-column width="42">
      <template #default="scope">
        <input type="checkbox" :disabled="selectionDisabled || (filesOnlySelection && scope.row.file_type!=='file')" :checked="selected.includes(scope.row.remote_path)" @change="emit('select',scope.row,($event.target as HTMLInputElement).checked)" />
      </template>
    </el-table-column>
    <el-table-column prop="name" label="名称" sortable min-width="160"><template #default="scope"><span :draggable="Boolean(canDrag) && selected.includes(scope.row.remote_path)" @dragstart="canDrag && emit('drag',$event)">{{ scope.row.is_dir ? '📁' : '·' }} {{ scope.row.name }}</span></template></el-table-column>
    <el-table-column prop="size" label="大小" sortable width="100"><template #default="scope">{{ scope.row.is_dir ? '—' : formatBytes(scope.row.size || 0) }}</template></el-table-column>
    <el-table-column prop="permissions" label="权限" width="110" />
    <el-table-column prop="modified_time" label="修改时间" sortable width="170" />
  </el-table>
</template>
<style scoped>.sftp-files {flex:1;min-height:120px;width:100%;}</style>
