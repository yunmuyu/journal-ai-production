import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const driver = readFileSync(new URL('../adobe/common.jsx', import.meta.url), 'utf8');
const { JFW } = runInNewContext(driver + '\n({ JFW });', {
  RGBColor: function () { this.typename = 'RGBColor'; },
  CMYKColor: function () { this.typename = 'CMYKColor'; },
  DocumentColorSpace: { CMYK: 'CMYK' },
});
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

test('normalizes nested near-black imports at the character level', () => {
  const frame = document([rgb(50, 51, 51), rgb(4, 0, 0)]).textFrames[1];
  frame.typename = 'TextFrame';
  const group = { typename: 'GroupItem', pageItems: [{ typename: 'GroupItem', pageItems: [frame] }] };
  for (const [space, type] of [['RGB', 'RGBColor'], ['CMYK', 'CMYKColor']]) {
    for (const character of frame.characters) character.characterAttributes.fillColor = rgb(50, 51, 51);
    JFW.normalizeImportedText(group, { documentColorSpace: space }, '原图.ai');
    JFW.assertEditableTextBlack({ textFrames: [frame] });
    assert.equal(frame.characters[0].characterAttributes.fillColor.typename, type);
  }
  assert.equal(frame.contents, '图表');
});

test('stops at import on possible contrast text before applying earlier changes', () => {
  const imported = document([rgb(4, 0, 0), rgb(255, 255, 255)]);
  const frame = imported.textFrames[1];
  frame.typename = 'TextFrame';
  assert.throws(
    () => JFW.normalizeImportedText({ textFrames: [frame] }, imported, '原图.ai'),
    /EDITABLE_TEXT_COLOR_IMPORT.*原图.ai.*第 2 字.*反白/,
  );
  assert.deepEqual(frame.characters[0].characterAttributes.fillColor, rgb(4, 0, 0));
});
