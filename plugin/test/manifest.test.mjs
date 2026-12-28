import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import * as hostPlugin from '../index.js';

const manifest = JSON.parse(fs.readFileSync(new URL('../package.json', import.meta.url), 'utf8'));

test('manifest version matches the Host export and engines.dsh covers DSH 0.4', () => {
  assert.equal(hostPlugin.version, manifest.version);
  const ranges = manifest.engines.dsh.split('||').map((range) => range.trim());
  assert.ok(ranges.includes('^0.3.0-rc.3'), 'keeps the previously supported DSH 0.3 prereleases');
  assert.ok(ranges.includes('^0.4.0-rc.1'), 'accepts the current DSH 0.4 prerelease');
});
