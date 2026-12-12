/** Compatibility for previously installed commands. Reinstall hooks for direct Python startup. */
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const rawArgs = process.argv.slice(2);
let python = process.env.UNIMEM_PYTHON || 'python3';
const forwarded = [];
for (let i = 0; i < rawArgs.length; i++) {
  if (rawArgs[i] === '--python') {
    const candidate = rawArgs[i + 1];
    if (!candidate) process.exit(2);
    const resolved = path.basename(candidate);
    if (!/^python(3(\.\d+)?)?(\.exe)?$/i.test(resolved) || !fs.existsSync(candidate) && candidate !== resolved) {
      process.stderr.write(`unimem: refusing non-Python interpreter ${candidate}\n`);
      process.exit(2);
    }
    python = candidate;
    i++;
    continue;
  }
  forwarded.push(rawArgs[i]);
}
const bridge = fileURLToPath(new URL('../hook_bridge.py', import.meta.url));
const child = spawn(python, ['-I', '-S', bridge, ...forwarded], {stdio: 'inherit'});
child.on('error', () => { process.exitCode = 1; });
child.on('exit', (code) => { process.exitCode = code ?? 1; });
