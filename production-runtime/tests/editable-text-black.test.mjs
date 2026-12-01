import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const driver = readFileSync(new URL('../adobe/common.jsx', import.meta.url), 'utf8');
const { JFW } = runInNewContext(driver + '\n({ JFW });');
const rgb = (red, green, blue) => ({ typename: 'RGBColor', red, green, blue });

function document(colors) {
  const contents = '图表字'.slice(0, colors.length);
  const characters = colors.map((fillColor, index) => ({
    contents: contents[index], characterAttributes: { fillColor },
  }));
  return { textFrames: [{ contents: ' ' }, { contents, characters }] };
}

test('allows exact black in the three Illustrator color models', () => {
  JFW.assertEditableTextBlack(document([
    rgb(0, 0, 0),
    { typename: 'GrayColor', gray: 100 },
    { typename: 'CMYKColor', cyan: 0, magenta: 0, yellow: 0, black: 100 },
  ]));
});

test('blocks a single off-black character and points to the correction', () => {
  for (const replacement of [rgb(0x32, 0x33, 0x33), rgb(4, 0, 0), rgb(255, 255, 255)]) {
    assert.throws(
      () => JFW.assertEditableTextBlack(document([rgb(0, 0, 0), replacement])),
      /EDITABLE_TEXT_COLOR.*#2.*第 2 字.*#000000/,
    );
  }
});
