import { test } from 'node:test';
import assert from 'node:assert/strict';
import { contrast, luminance } from '../src/lib/contrast.js';

test('contrast of black on white is 21:1', () => {
	assert.equal(contrast('#ffffff', '#000000'), 21);
});

test('short hex colours contrast as the long forms', () => {
	assert.equal(contrast('#fff', '#000'), contrast('#ffffff', '#000000'));
	assert.equal(contrast('#fff', '#000'), 21);
	assert.equal(contrast('#2b5', '#fff'), contrast('#22bb55', '#ffffff'));
	assert.equal(luminance('#abc'), luminance('#aabbcc'));
});

test('rgb() colours contrast as hex colours, with comma or space syntax', () => {
	assert.equal(contrast('rgb(255 255 255)', 'rgb(0 0 0)'), 21);
	assert.equal(contrast('rgb(255, 255, 255)', '#000'), 21);
	assert.equal(contrast('rgba(255,255,255,0.5)', '#000'), 21);
	assert.equal(contrast('rgb(255 255 255 / 50%)', '#000'), 21);
});
