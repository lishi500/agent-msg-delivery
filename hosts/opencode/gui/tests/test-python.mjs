import {execFileSync} from 'node:child_process';
import {isAbsolute} from 'node:path';

// Discover an absolute interpreter path for both fixtures and the real stdio bridge.
// The override is an executable path/name, not a shell command or argv string.
export function testPython() {
  const override = process.env.AGENT_MSG_DELIVERY_TEST_PYTHON;
  const candidates = override ? [[override, []]] : process.platform === 'win32' ? [['python', []], ['py', ['-3']]] : [['python3', []]];
  for (const [command, args] of candidates) {
    try {
      const python = execFileSync(command,[...args,'-c','import sys; print(sys.executable)'],{encoding:'utf8',env:{...process.env,PYTHONIOENCODING:'utf-8'},windowsHide:true,timeout:10000}).trim();
      if (isAbsolute(python)) return python;
    } catch { /* Try the next native launcher. */ }
  }
  throw Error('Python 3 is required; set AGENT_MSG_DELIVERY_TEST_PYTHON to the interpreter executable.');
}
