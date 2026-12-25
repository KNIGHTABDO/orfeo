import { execFileSync } from 'node:child_process';
import { gentle } from './common.mjs';
gentle();
function compile(...args) {
  execFileSync('rustc', ['--edition=2021', 'pixels.rs', '-O', '-C', 'target-cpu=native', ...args], {
    stdio: 'inherit',
  });
}
compile('--crate-type=cdylib', '-o', '.work/pixels.' + (process.platform === 'win32' ? 'dll' : 'so'));
const tests = '.work/pixel-tests' + (process.platform === 'win32' ? '.exe' : '');
compile('--test', '-o', tests);
execFileSync('./' + tests, [], { stdio: 'inherit' });
