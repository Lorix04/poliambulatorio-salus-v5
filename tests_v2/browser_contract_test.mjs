/** Browser component gate, not a live-backend E2E claim. Missing runtime fails. */
import { execFile } from 'node:child_process';
import { existsSync, readdirSync } from 'node:fs';
import { dirname, resolve, basename } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const execute = promisify(execFile);
function runtime() {
  if (process.env.SALUS_PLAYWRIGHT_PYTHON) return process.env.SALUS_PLAYWRIGHT_PYTHON;
  // Reuse an existing local QA runtime without installing dependencies or secrets.
  const privateRoot = resolve(root, '..', `${basename(root)}_private`);
  if (existsSync(privateRoot)) for (const dir of readdirSync(privateRoot).sort().reverse()) {
    if (!dir.startsWith('qa-')) continue;
    const candidate = resolve(privateRoot, dir, 'tools', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
    if (existsSync(candidate)) return candidate;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}
export async function browserContract(name) {
  try {
    const { stdout } = await execute(runtime(), [resolve(root, 'tests_v2/browser_f44_f45_contracts.py'), '--case', name], { cwd: root, timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim());
    if (result.case !== name || result.status !== 'PASS') throw Error(`Invalid browser result: ${stdout}`);
    return result;
  } catch (error) {
    throw new Error(`Browser contract ${name} failed. Install Playwright Chromium in a test Python runtime and set SALUS_PLAYWRIGHT_PYTHON if needed.\n${error.stderr || error.message}`, { cause: error });
  }
}
