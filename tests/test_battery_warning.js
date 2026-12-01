const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const model = {};
vm.createContext(model);
vm.runInContext(fs.readFileSync('BatteryWarning.js', 'utf8').replace(/^\.pragma library\s*/, ''), model);
const state = (present, battery, charging, percent, external = true, warning = true) => model.state(present, battery, charging, percent, external, warning);
for (const [p, expected] of [[1,'hidden'],[.15,'hidden'],[.1499,'orange-blink'],[.10,'orange-blink'],[.0999,'orange-red'],[.05,'orange-red'],[.0499,'red-blink'],[0,'red-blink']]) assert.strictEqual(state(true, true, false, p), expected);
assert.strictEqual(state(true, false, true, .04), 'charging');
assert.strictEqual(state(true, false, false, .04), 'external');
assert.strictEqual(state(true, true, false, .04, false, true), 'red-blink');
assert.strictEqual(state(true, true, false, .04, true, false), 'hidden');
assert.strictEqual(state(true, false, true, .04, false, true), 'hidden');
assert.strictEqual(state(true, false, false, .04, true, false), 'external');
for (const p of [NaN, undefined, -1, 2]) assert.strictEqual(state(true, true, false, p), 'hidden');
for (const battery of [true, false]) assert.strictEqual(state(false, battery, true, 0), 'hidden');
// Transitions from every warning level immediately follow the live power source.
for (const p of [.149, .099, .049]) { assert.notStrictEqual(state(true, true, false, p), 'hidden'); assert.strictEqual(state(true, false, true, p), 'charging'); assert.strictEqual(state(true, false, false, p), 'external'); }
console.log('Battery warning thresholds and transitions passed');
