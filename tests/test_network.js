const assert = require('assert');
const Model = require('../network/Model.js');

// Sanitization: normal SSIDs, internal spaces, control/line-break chars, length bounds.
assert.strictEqual(Model.sanitizeSsid('HomeWiFi'), 'HomeWiFi');
assert.strictEqual(Model.sanitizeSsid('  Cafe Guest 5GHz  '), 'Cafe Guest 5GHz');
assert.strictEqual(Model.sanitizeSsid('Line1\nLine2\r\tEnd\u2028Sep\u2029End2'), 'Line1 Line2 End Sep End2');
assert.strictEqual(Model.sanitizeSsid('\x00\x07   '), '');
assert.strictEqual(Model.sanitizeSsid(null), '');
assert.strictEqual(Model.sanitizeSsid(undefined), '');
assert.strictEqual(Model.sanitizeSsid('A'.repeat(200)).length, 128);

// Connected SSID extraction from NetworkManager network list.
assert.strictEqual(Model.connectedWifiSsid(null), '');
assert.strictEqual(Model.connectedWifiSsid([]), '');
assert.strictEqual(Model.connectedWifiSsid([
  { name: 'NetA', connected: false },
  { name: 'NetB', connected: false },
]), '');
assert.strictEqual(Model.connectedWifiSsid([
  { name: 'NetA', connected: false },
  { name: 'NetB', connected: true },
]), 'NetB');
assert.strictEqual(Model.connectedWifiSsid([
  { name: '', connected: true },
]), '');

// Wi-Fi pill subtitle across disabled, disconnected, connected, switching, and long SSID states.
assert.strictEqual(Model.wifiPillSubtitle(false, ''), 'Off');
assert.strictEqual(Model.wifiPillSubtitle(false, 'HomeWiFi'), 'Off');
assert.strictEqual(Model.wifiPillSubtitle(true, ''), 'Not connected');
assert.strictEqual(Model.wifiPillSubtitle(true, '   '), 'Not connected');
assert.strictEqual(Model.wifiPillSubtitle(true, 'HomeWiFi'), 'HomeWiFi');

const longSsid = 'Very-Long-Enterprise-Conference-Guest-Wireless-Network-5GHz-Floor-12';
assert.strictEqual(Model.wifiPillSubtitle(true, longSsid), longSsid);

// State transition sequence: Off -> Disconnected -> Connected A -> Switched B -> Disconnected -> Off.
const transitions = [
  [false, [], 'Off'],
  [true, [{ name: 'Home', connected: false }, { name: 'Office', connected: false }], 'Not connected'],
  [true, [{ name: 'Home', connected: true }, { name: 'Office', connected: false }], 'Home'],
  [true, [{ name: 'Home', connected: false }, { name: 'Office', connected: true }], 'Office'],
  [true, [{ name: 'Home', connected: false }, { name: 'Office', connected: false }], 'Not connected'],
  [false, [{ name: 'Home', connected: true }], 'Off'],
];
for (const [enabled, nets, expected] of transitions) {
  const ssid = Model.connectedWifiSsid(nets);
  assert.strictEqual(Model.wifiPillSubtitle(enabled, ssid), expected);
}

// Enterprise Wi-Fi credential validation (Finding #6): reject empty, multiline, NUL, and oversized values.
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', 'alice@corp', 's3cr3t! pass').ok, true);
assert.strictEqual(Model.validateEnterpriseCredentials('', 'alice', 'pass').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', '', 'pass').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', 'alice', '').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('Corp\nWiFi', 'alice', 'pass').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', 'alice\nbob', 'pass').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', 'alice', 'line1\nset 802-1x.identity evil').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', 'alice', 'line1\rline2').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', 'alice', 'null\x00byte').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', 'a'.repeat(257), 'pass').ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials('CorpWiFi', 'alice', 'p'.repeat(513)).ok, false);
assert.strictEqual(Model.validateEnterpriseCredentials(null, 'alice', 'pass').ok, false);
assert.ok(Model.enterpriseConnectScript.includes('unset pw'), 'enterprise script must unset pw');
assert.ok(Model.enterpriseConnectScript.includes('[ -n "$u" ]'), 'enterprise script must verify uuidgen');

// Interface path component validation (Finding #10)
assert.strictEqual(Model.isValidInterfaceName('wlan0'), true);
assert.strictEqual(Model.isValidInterfaceName('enp0s31f6'), true);
assert.strictEqual(Model.isValidInterfaceName('br-01_2.3'), true);
assert.strictEqual(Model.isValidInterfaceName(''), false);
assert.strictEqual(Model.isValidInterfaceName('.'), false);
assert.strictEqual(Model.isValidInterfaceName('..'), false);
assert.strictEqual(Model.isValidInterfaceName('../lo'), false);
assert.strictEqual(Model.isValidInterfaceName('wlan0/rx_bytes'), false);
assert.strictEqual(Model.isValidInterfaceName('wlan0;id'), false);
assert.strictEqual(Model.isValidInterfaceName('a'.repeat(65)), false);
assert.strictEqual(Model.isValidInterfaceName(null), false);

console.log('Network Wi-Fi SSID & Enterprise model tests passed');
