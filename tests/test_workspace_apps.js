const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const context = {};
vm.createContext(context);
vm.runInContext(fs.readFileSync('WorkspaceApps.js', 'utf8').replace(/^\.pragma library\s*/, ''), context);
const list = [
  {workspace:{id:1}, wayland:{appId:'browser'}},
  {workspace:{id:1}, wayland:{appId:'terminal'}},
  {workspace:{id:1}, wayland:{appId:'browser'}},
  {workspace:{id:2}, wayland:{appId:'editor'}},
  {workspace:{id:2}, wayland:{appId:'dialog', parent:{}}},
  {workspace:{id:3}, lastIpcObject:{class:'fallback'}},
];
assert.deepStrictEqual(Array.from(context.forWorkspace(list, 1)), ['browser','terminal']);
assert.deepStrictEqual(Array.from(context.forWorkspace({0:list[0],1:list[1],length:2}, 1)), ['browser','terminal']);
assert.deepStrictEqual(Array.from(context.forWorkspace(list, 2)), ['editor']);
assert.deepStrictEqual(Array.from(context.forWorkspace(list, 3)), ['fallback']);
assert.deepStrictEqual(Array.from(context.forWorkspace(list, 4)), []);
assert.deepStrictEqual(Array.from(context.forWorkspace(list, -1)), []);
console.log('Workspace application selection passed');
