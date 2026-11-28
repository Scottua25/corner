const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const context = {};
vm.createContext(context);
vm.runInContext(fs.readFileSync('Settings.js', 'utf8').replace(/^\.pragma library\s*/, ''), context);

assert.strictEqual(context.valid('workspace', 'count', 10), true);
assert.strictEqual(context.valid('workspace', 'count', 11), false);
assert.strictEqual(context.valid('workspace', 'sidebarPosition', 'left'), true);
assert.strictEqual(context.valid('workspace', 'sidebarPosition', 'sideways'), false);
for (const position of ['top-left', 'top-center', 'top-right', 'bottom-left', 'bottom-center', 'bottom-right']) {
  assert.strictEqual(context.valid('', 'position', position), true);
  assert.strictEqual(context.normalize({position}).position, position);
}
assert.strictEqual(context.valid('', 'position', 'middle-left'), false);
assert.strictEqual(context.normalize({position: 'middle-left'}).position, 'bottom-left');
assert.strictEqual(context.normalize({position: 'middle-right'}).position, 'bottom-right');
assert.strictEqual(context.normalize({position: 'unknown'}).position, 'bottom-right');
assert.strictEqual(context.valid('weather', 'refreshMinutes', 4), false);
assert.strictEqual(context.valid('weather', 'refreshMinutes', 30), true);
assert.strictEqual(context.valid('', 'hoverEnabled', 'false'), false);
assert.strictEqual(context.valid('', 'dateFormat', ''), false);
assert.strictEqual(context.valid('', 'dateFormat', 'dddd, MMMM d'), true);
assert.strictEqual(context.valid('controls', 'hidden', ['wifi', 'audio']), true);
assert.strictEqual(context.valid('controls', 'hidden', ['wifi', 'wifi']), false);
const qtList = { 0: 'calendar-id', length: 1 };
const converted = context.inputValue('calendar', 'hiddenCalendars', qtList);
assert.strictEqual(context.valid('calendar', 'hiddenCalendars', converted), true);
assert.strictEqual(context.valid('calendar', 'hiddenCalendars', context.inputValue('calendar', 'hiddenCalendars', {0: 'id', 1: 'id', length: 2})), false);
assert.strictEqual(context.valid('calendar', 'hiddenCalendars', context.inputValue('calendar', 'hiddenCalendars', {length: 51})), false);
assert.strictEqual(context.inputValue('weather', 'location', qtList), qtList);
assert.strictEqual(context.valid('controls', '__proto__', {}), false);
const defaults = context.normalize({ workspace: { count: 100 }, hoverExitDelay: -1, animations: 'invalid' });
assert.strictEqual(defaults.workspaceCount, 5);
assert.strictEqual(defaults.workspaceSidebarPosition, 'automatic');
assert.strictEqual(defaults.hoverExitDelay, 180);
assert.strictEqual(defaults.animations, 'system');
console.log('Settings validation passed');
