import { createApp } from 'vue'
import { ElTag } from 'element-plus'
import 'element-plus/theme-chalk/base.css'
import 'element-plus/theme-chalk/el-tag.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import '../../src/theme/tokens.css'
import '../../src/theme/dark.css'
import '../../src/theme/element-plus.css'
import Workspace from './Workspace.vue'
import './workspace.css'

createApp(Workspace).component('ElTag', ElTag).mount('#app')
