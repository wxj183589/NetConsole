import { projectRcPackagedIdentity } from '../src/main/rc-packaged-identity.mjs'

const [command, kind, ...extra] = process.argv.slice(2)
if (command !== '--describe' || (kind !== 'installed' && kind !== 'portable') || extra.length) {
  console.error('NETCONSOLE_RC_BUILD_BLOCKED: use --describe installed or --describe portable; no RC build is enabled.')
  process.exitCode = 2
} else {
  console.log(JSON.stringify(projectRcPackagedIdentity(kind), null, 2))
}
