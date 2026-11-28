const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');
const Model = require('../power/Model.js');
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'corner-battery-'));
const script = path.join(__dirname, '../power/telemetry.sh');
function fixture(name, data) {
  const dir = path.join(root, name); fs.mkdirSync(dir);
  for (const [key, value] of Object.entries(data)) fs.writeFileSync(path.join(dir, key), String(value) + '\n');
  return dir;
}
function read(mode) { return Model.parseKeyValue(execFileSync('/bin/sh', [script, mode, root], { encoding: 'utf8' })); }
const states = {Charging: 1, Discharging: 2, FullyCharged: 4, PendingCharge: 5};
const battery = {isPresent: true, percentage: 0.96, state: states.FullyCharged};
try {
  assert.deepStrictEqual(read('all'), {});
  fixture('AC', {type:'Mains'});
  fixture('external', {type:'Battery', scope:'Device', present:1});
  const sys = fixture('BAT42', {type:'Battery', present:1, status:'Not charging', capacity:96,
    charge_full_design:5000000, charge_full:4746000, charge_now:4555000,
    voltage_now:12788000, voltage_min_design:11550000, current_now:0, cycle_count:0});
  let raw = read('all'), t = Model.telemetry(raw);
  assert.strictEqual(raw.device, 'BAT42');
  assert.strictEqual(t.health, 94.92); assert.strictEqual(t.design, 5); assert.strictEqual(t.full, 4.746);
  assert.strictEqual(t.capacityUnit, 'Ah'); assert.strictEqual(t.voltage, 12.788);
  assert.strictEqual(t.current, 0); assert.strictEqual(t.power, 0); assert.strictEqual(t.cycles, 0);
  assert.strictEqual(t.limit, null); assert.strictEqual(Model.batteryState(battery, false, states, t), 'plugged');
  assert.strictEqual(Model.batteryState(battery, false, states, {...t, limit:80}), 'plugged');
  assert.strictEqual(Model.batteryState(battery, false, states, {...t, status:'Threshold holding', limit:80}), 'holding');
  assert.strictEqual(Model.batteryState(battery, false, states, {...t, status:'Charging'}), 'charging');
  assert.strictEqual(Model.batteryState(battery, true, states, {...t, status:'Discharging'}), 'discharging');
  assert.strictEqual(Model.batteryState(battery, false, states, {...t, status:'Full'}), 'full');
  assert.strictEqual(Model.batteryState({isPresent:false}, false, states, t), 'unavailable');
  assert.strictEqual(Model.batteryState({...battery, state:states.PendingCharge}, false, states, {}), 'plugged');
  const dyn = read('dynamic'); assert.strictEqual(dyn.charge_full, undefined);
  fs.rmSync(sys, {recursive:true});
  fixture('BAT9', {type:'Battery', status:'Discharging', energy_full_design:60000000, energy_full:54000000,
    voltage_now:12000000, power_now:12500000, current_now:'invalid', capacity:42});
  t = Model.telemetry(read('all'));
  assert.strictEqual(t.health, 90); assert.strictEqual(t.design, 60); assert.strictEqual(t.full, 54);
  assert.strictEqual(t.capacityUnit, 'Wh'); assert.strictEqual(t.power, 12.5); assert.strictEqual(t.current, null);
  assert.strictEqual(t.cycles, null); assert.strictEqual(t.limit, null);
  assert.strictEqual(Model.telemetry({energy_full:'10'}).full, 0.00001);
  assert.strictEqual(Model.telemetry({charge_full:'-1', cycle_count:'NaN'}).health, null);
  assert.strictEqual(Model.number('', true), null); assert.strictEqual(Model.number('0', true), 0);
  console.log('Battery telemetry and state tests passed');
} finally { fs.rmSync(root, {recursive:true, force:true}); }
