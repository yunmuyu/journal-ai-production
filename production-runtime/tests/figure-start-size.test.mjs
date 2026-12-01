import assert from 'node:assert/strict';
import { test } from 'node:test';
import { validatePlan } from '../lib/core.mjs';

test('rejects manually reduced starting type for editable art', () => {
  const plan = {
    version: 1, figureId: 'f_example', sourceHash: 'a'.repeat(64),
    route: 'vector-reletter', widthMm: 80, columnConstraint: 'single',
    replacements: [{ index: 0, expected: '原字', text: '新字' }],
  };
  for (const fontSize of [6, 7, 7.45]) {
    assert.throws(() => validatePlan({ ...plan, fontSize }), /FONT_BASE_REQUIRED.*8 pt.*实测宽度/);
  }
  assert.doesNotThrow(() => validatePlan({ ...plan, fontSize: 8 }));
});
