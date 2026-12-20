const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const model = {};
vm.createContext(model);
vm.runInContext(fs.readFileSync('BatteryWarning.js', 'utf8').replace(/^\.pragma library\s*/, ''), model);

const state = (present, battery, charging, percent, external = true, warning = true) =>
  model.state(present, battery, charging, percent, external, warning);
const describe = (present, battery, charging, percent, external = true, warning = true) =>
  model.describe(present, battery, charging, percent, external, warning);

// Discharging visibility and warning threshold boundaries (< 5% critical, < 15% low, >= 15% hidden).
for (const [p, expected] of [
  [1, 'hidden'],
  [0.76, 'hidden'],
  [0.5, 'hidden'],
  [0.15, 'hidden'],
  [0.1499, 'low'],
  [0.14, 'low'],
  [0.05, 'low'],
  [0.0499, 'critical'],
  [0.04, 'critical'],
  [0, 'critical'],
]) {
  assert.strictEqual(state(true, true, false, p), expected, `discharging state at ${p}`);
}

// Color thresholds are strictly level-based and independent of charging status.
const expectedColor = (p) => (p < 0.15 ? '#ff4545' : p < 0.76 ? '#ffb340' : '#30d158');
for (const p of [0, 0.04, 0.0499, 0.05, 0.14, 0.1499, 0.15, 0.5, 0.75, 0.7599, 0.76, 0.85, 1]) {
  assert.strictEqual(model.colorForPercentage(p), expectedColor(p), `color at ${p}`);

  // AC charging: always visible when external enabled, plug symbol, clockwise sweep, never flashing.
  const chg = describe(true, false, true, p);
  assert.strictEqual(chg.visible, true);
  assert.strictEqual(chg.mode, 'charging');
  assert.strictEqual(chg.color, expectedColor(p));
  assert.strictEqual(chg.symbol, model.GLYPH_PLUG);
  assert.strictEqual(chg.sweep, true);
  assert.strictEqual(chg.flash, false);
  assert.strictEqual(chg.percentText.includes('%'), false);

  // AC connected, not charging: always visible when external enabled, plug symbol, no sweep, no flash.
  const ext = describe(true, false, false, p);
  assert.strictEqual(ext.visible, true);
  assert.strictEqual(ext.mode, 'external');
  assert.strictEqual(ext.color, expectedColor(p));
  assert.strictEqual(ext.symbol, model.GLYPH_PLUG);
  assert.strictEqual(ext.sweep, false);
  assert.strictEqual(ext.flash, false);
  assert.strictEqual(ext.percentText.includes('%'), false);
}

// Discharging visible states (< 15%): battery symbol, red color, no sweep, flash only < 5%.
for (const [p, expectedText, expectedFlash] of [
  [0.1499, '14', false],
  [0.14, '14', false],
  [0.05, '5', false],
  [0.0499, '4', true],
  [0.01, '1', true],
  [0, '0', true],
]) {
  const low = describe(true, true, false, p);
  assert.strictEqual(low.visible, true);
  assert.strictEqual(low.color, '#ff4545');
  assert.strictEqual(low.symbol, model.GLYPH_BATTERY);
  assert.strictEqual(low.sweep, false);
  assert.strictEqual(low.flash, expectedFlash);
  assert.strictEqual(low.percentText, expectedText);
}

// Integer percentage formatting has no floating-point off-by-one errors across 0..100%.
for (let i = 0; i <= 100; i++) {
  assert.strictEqual(model.displayPercent(i / 100), i, `integer percent ${i}`);
}
assert.strictEqual(model.displayPercent(0.7599), 75);
assert.strictEqual(model.displayPercent(0.1499), 14);
assert.strictEqual(model.displayPercent(0.0499), 4);

// Settings toggles independently control external power and low-battery warnings.
assert.strictEqual(state(true, true, false, 0.04, false, true), 'critical');
assert.strictEqual(state(true, true, false, 0.04, true, false), 'hidden');
assert.strictEqual(state(true, true, false, 0.12, true, false), 'hidden');
assert.strictEqual(state(true, false, true, 0.04, false, true), 'hidden');
assert.strictEqual(state(true, false, false, 0.85, false, true), 'hidden');
assert.strictEqual(state(true, false, false, 0.04, true, false), 'external');
assert.strictEqual(state(true, false, true, 0.5, true, false), 'charging');

// Invalid percentages and missing batteries always hide cleanly.
for (const p of [NaN, undefined, -0.01, -1, 1.01, 2, Infinity]) {
  assert.strictEqual(state(true, true, false, p), 'hidden');
  assert.strictEqual(state(true, false, true, p), 'hidden');
  assert.strictEqual(describe(true, false, true, p).visible, false);
}
for (const battery of [true, false]) {
  assert.strictEqual(state(false, battery, true, 0.5), 'hidden');
  assert.strictEqual(describe(false, battery, false, 0.04).visible, false);
}

// Live transitions between discharging warnings and AC charging/external immediately follow power source.
for (const p of [0.149, 0.099, 0.049]) {
  const onBatt = describe(true, true, false, p);
  const onChg = describe(true, false, true, p);
  const onAcIdle = describe(true, false, false, p);
  assert.strictEqual(onBatt.visible, true);
  assert.strictEqual(onBatt.symbol, model.GLYPH_BATTERY);
  assert.strictEqual(onChg.mode, 'charging');
  assert.strictEqual(onChg.symbol, model.GLYPH_PLUG);
  assert.strictEqual(onChg.sweep, true);
  assert.strictEqual(onChg.flash, false);
  assert.strictEqual(onChg.color, '#ff4545');
  assert.strictEqual(onAcIdle.mode, 'external');
  assert.strictEqual(onAcIdle.symbol, model.GLYPH_PLUG);
  assert.strictEqual(onAcIdle.sweep, false);
  assert.strictEqual(onAcIdle.flash, false);
  assert.strictEqual(onAcIdle.color, '#ff4545');
}

console.log('Battery indicator visibility, thresholds, colors, and transitions passed');
