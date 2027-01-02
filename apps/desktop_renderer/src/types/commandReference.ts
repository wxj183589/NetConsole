export interface CommandReference {
  id: string
  module: string
  device_scope: string
  vendor: string
  protocol: string
  category: string
  command_template: string
  parameters: Array<Record<string, string>>
  pre_commands: string[]
  purpose: string
  output_log: string
  parser: string
  consumer: string
  risk_level: string
  interactive_input: boolean
  is_cli: boolean
  read_only: boolean | null
  modifies_device_config: boolean
  requires_interactive_confirmation: boolean
  source_locations: string[]
  zte_adaptation_status: string
  comware_command: string
  zte_command: string
  parser_status: string
  notes: string
}

export interface CommandReferenceTemplate {
  id: string
  module: string
  device_scope: string
  vendor: string
  protocol: string
  category: string
  command_template: string
  purpose: string
  notes: string
  risk_level: string
  interactive_input: boolean
  is_cli: boolean
}

export interface CommandReferencePage {
  items: CommandReference[]
  filters: {
    modules: string[]
    device_scopes: string[]
    vendors: string[]
    protocols: string[]
    categories: string[]
    risk_levels: string[]
  }
  summary: { total: number; shown: number; switch_count: number; non_cli_count: number }
}

export interface CommandReferenceQuery {
  query?: string
  modules?: string[]
  device_scopes?: string[]
  vendors?: string[]
  protocols?: string[]
  categories?: string[]
  risk_levels?: string[]
}

export interface CommandReferenceExportTask {
  id: string
  status: string
  cancellable: boolean
  message: string
  result: Record<string, unknown>
}
