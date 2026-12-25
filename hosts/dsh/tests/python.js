import { execFileSync } from 'node:child_process'
import { pythonCandidates } from '../lib/core.js'

let executable
export function pythonSync(args, options) {
  if (!executable) {
    const candidates = process.env.AGENT_MSG_DELIVERY_TEST_PYTHON ? [[process.env.AGENT_MSG_DELIVERY_TEST_PYTHON]] : pythonCandidates()
    executable = candidates.find(([command, ...prefix]) => {
      try {
        execFileSync(command, [...prefix, '-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'],
          { timeout: 2500, stdio: 'ignore', windowsHide: true })
        return true
      } catch { return false }
    })
    if (!executable) throw new Error('Tests require Python 3.8+; set AGENT_MSG_DELIVERY_TEST_PYTHON to its executable')
  }
  const [command, ...prefix] = executable
  return execFileSync(command, [...prefix, ...args], { windowsHide: true, ...options })
}
