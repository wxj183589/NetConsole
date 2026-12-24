import resource from '../../../../../resources/command_reference.json'
import type { CommandReference, CommandReferencePage, CommandReferenceQuery } from '../../types/commandReference'

// The versioned documentation itself, not an execution Profile, user data or
// a migrated database. Vite bundles this same resource into the product.
const references: CommandReference[]=resource.items.map(item=>({
  ...item,
  parameters:item.parameters.map(parameter=>typeof parameter==='string'?{name:parameter,description:''}:parameter),
  read_only:item.risk_level==='read_only'?true:item.risk_level==='config_write'?false:null,
  modifies_device_config:item.risk_level==='config_write',
  requires_interactive_confirmation:item.interactive_input,
})).sort((a,b)=>a.module.localeCompare(b.module)||a.category.localeCompare(b.category)||a.command_template.localeCompare(b.command_template)||a.id.localeCompare(b.id))

const fields={modules:'module',device_scopes:'device_scope',vendors:'vendor',protocols:'protocol',categories:'category',risk_levels:'risk_level'} as const
export function bundledCommandReferences(query:CommandReferenceQuery={}):CommandReferencePage{
  const keyword=(query.query??'').trim().toLocaleLowerCase()
  const items=references.filter(item=>{
    const blob=[item.id,item.module,item.device_scope,item.vendor,item.protocol,item.category,item.command_template,item.purpose,item.parser,item.consumer,item.notes,...item.source_locations].join(' ').toLocaleLowerCase()
    return (!keyword||blob.includes(keyword))&&Object.entries(fields).every(([key,field])=>{
      const chosen=query[key as keyof typeof fields]
      return !chosen?.length||chosen.includes(item[field])
    })
  })
  const options=(field:keyof CommandReference)=>[...new Set(references.map(item=>String(item[field]??'')).filter(Boolean))].sort()
  return {items:items.map(item=>({...item})),filters:{
    modules:options('module'),device_scopes:options('device_scope'),vendors:options('vendor'),protocols:options('protocol'),categories:options('category'),risk_levels:options('risk_level'),
  },summary:{total:references.length,shown:items.length,switch_count:references.filter(item=>item.device_scope.startsWith('交换机')).length,non_cli_count:references.filter(item=>!item.is_cli).length}}
}
