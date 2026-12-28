// Lets `node --test tests/frontend/` work: Node 22 runs a directory argument as a module.
import('./smoke.test.mjs');
import('./companies.test.mjs');
import('./session.test.mjs');
import('./screens.test.mjs');
import('./viewer.test.mjs');

// These mount pages of their own, and the globals of this process belong to screens.test.mjs.
Promise.all([import('node:test'), import('node:assert/strict'), import('node:child_process'), import('node:path')]).then(
  ([{ test }, { default: assert }, { spawn }, { join }]) => ['systemcheck.test.mjs', 'emailcodes.test.mjs', 'autopilot.test.mjs'].forEach((file) => test(`${file} passes in a process of its own`, async () => {
    const { NODE_TEST_CONTEXT, ...env } = process.env; // or the child would report to our own runner
    const child = spawn(process.execPath, ['--test', join(__dirname, file)], { env });
    let output = '';
    child.stdout.on('data', (data) => { output += data; });
    const code = await new Promise((resolve) => child.on('close', resolve));
    assert.equal(code, 0, output);
  })));
