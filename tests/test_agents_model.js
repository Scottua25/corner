const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

const context = {};
vm.createContext(context);
vm.runInContext(
  fs.readFileSync('agents/Model.js', 'utf8').replace(/^\.pragma library\s*/, ''),
  context
);
const plain = v => JSON.parse(JSON.stringify(v));

// 1. Agent ID & HTTPS URL & asset candidate validation
assert.strictEqual(context.safeAgentId('claude'), 'claude');
assert.strictEqual(context.safeAgentId('open-router_2'), 'open-router_2');
assert.strictEqual(context.safeAgentId('../etc/passwd'), '');
assert.strictEqual(context.safeAgentId('UPPER'), '');
assert.strictEqual(context.safeAgentId('a'.repeat(65)), '');

assert.strictEqual(context.safeHttpsUrl('https://claude.ai/oauth/login?code=1'), 'https://claude.ai/oauth/login?code=1');
assert.strictEqual(context.safeHttpsUrl('https://user:pass@claude.ai/oauth/login'), '');
assert.strictEqual(context.safeHttpsUrl('http://example.com'), '');
assert.strictEqual(context.safeHttpsUrl('javascript:alert(1)'), '');
assert.strictEqual(context.safeHttpsUrl('https://example.com/bad\nline'), '');
assert.strictEqual(context.safeHttpsUrl('https://example.com/' + 'a'.repeat(2100)), '');

assert.strictEqual(context.safeAccountId('main', false), 'main');
assert.strictEqual(context.safeAccountId('work-2.acct', false), 'work-2.acct');
assert.strictEqual(context.safeAccountId(':primary', true), ':primary');
assert.strictEqual(context.safeAccountId(':primary', false), '');
assert.strictEqual(context.safeAccountId('--help', false), '');
assert.strictEqual(context.safeAccountId('-rf', false), '');
assert.strictEqual(context.safeAccountId('../escape', false), '');
assert.strictEqual(context.safeAccountId('bad id', false), '');
assert.strictEqual(context.safeAccountId('a'.repeat(129), false), '');

assert.strictEqual(context.safeAccountLabel('Work'), 'Work');
assert.strictEqual(context.safeAccountLabel('  Side project  '), 'Side project');
assert.strictEqual(context.safeAccountLabel('--flag'), '');
assert.strictEqual(context.safeAccountLabel('-x'), '');
assert.strictEqual(context.safeAccountLabel('bad\nlabel'), '');
assert.strictEqual(context.safeAccountLabel(''), '');
assert.strictEqual(context.safeAccountLabel('a'.repeat(81)), '');

// 1b. Switch threshold validation, resilient i18n fallback, and starter commands
assert.strictEqual(context.safeSwitchThreshold(50), 50);
assert.strictEqual(context.safeSwitchThreshold(95), 95);
assert.strictEqual(context.safeSwitchThreshold(100), 100);
assert.strictEqual(context.safeSwitchThreshold('85'), 85);
assert.strictEqual(context.safeSwitchThreshold(' 90% '), 90);
assert.strictEqual(context.safeSwitchThreshold(49), -1);
assert.strictEqual(context.safeSwitchThreshold(101), -1);
assert.strictEqual(context.safeSwitchThreshold(90.5), -1);
assert.strictEqual(context.safeSwitchThreshold(''), -1);
assert.strictEqual(context.safeSwitchThreshold('-90'), -1);
assert.strictEqual(context.safeSwitchThreshold('abc'), -1);
assert.strictEqual(context.safeSwitchThreshold(Number.NaN), -1);
assert.strictEqual(context.safeSwitchThreshold(null), -1);

const i18n46 = {
  t: key => ({ 'agents.addTitle': 'Add an agent', 'agents.letsMakeSomethingCool': "Let's make something cool" }[key] || key),
};
const i18n45 = {
  t: key => ({ 'agents.addAccount': 'Add an account', 'agents.subscriptions': 'Subscriptions', 'agents.active': 'Active (4.5)' }[key] || key),
};
const i18nEmpty = { t: key => key };
assert.strictEqual(context.translate(i18n46, ['agents.addTitle', 'agents.addAccount'], 'Fallback'), 'Add an agent');
assert.strictEqual(context.translate(i18n45, ['agents.addTitle', 'agents.addAccount'], 'Fallback'), 'Add an account');
assert.strictEqual(context.translate(i18nEmpty, ['agents.addTitle', 'agents.addAccount'], 'Fallback'), 'Fallback');
assert.strictEqual(context.translate(i18n45, 'agents.active', 'Active'), 'Active (4.5)');
assert.strictEqual(context.translate(i18n46, 'agents.active', 'Active'), 'Active');
assert.strictEqual(context.translate(null, 'agents.active', 'Active'), 'Active');

assert.deepStrictEqual(
  plain(context.starterCommand({ kind: 'app', prompt: 'Make app via omarchy-make-app' }, true)),
  ['omarchy-agent-make', 'app']
);
assert.deepStrictEqual(
  plain(context.starterCommand({ kind: 'app', prompt: 'Make app via omarchy-make-app' }, false)),
  ['omarchy-agent-prompt', 'Make app via omarchy-make-app']
);
assert.deepStrictEqual(
  plain(context.starterCommand({ kind: 'unknown', prompt: 'Custom prompt' }, true)),
  ['omarchy-agent-prompt', 'Custom prompt']
);
assert.deepStrictEqual(plain(context.starterCommand(null, true)), []);

assert.deepStrictEqual(
  plain(context.iconAssetCandidates('claude', '/usr/share/omarchy/shell/plugins/agents', true)),
  [
    'file:///usr/share/omarchy/shell/plugins/agents/assets/claude-light.svg',
    'file:///usr/share/omarchy/shell/plugins/agents/assets/claude.svg',
  ]
);
assert.deepStrictEqual(
  plain(context.iconAssetCandidates('claude', '/usr/share/omarchy/shell/plugins/agents/', false)),
  ['file:///usr/share/omarchy/shell/plugins/agents/assets/claude.svg']
);
assert.deepStrictEqual(plain(context.iconAssetCandidates('../escape', '/usr/share/omarchy/shell/plugins/agents', false)), []);
assert.deepStrictEqual(plain(context.iconAssetCandidates('claude', 'relative/dir', false)), []);

// 2. Bar config settings extraction & merging over defaults
const barCfg = {
  layout: {
    right: [
      { id: 'omarchy.audio' },
      {
        id: 'omarchy.agents',
        refreshIntervalSec: 300,
        syncMode: 'On',
        syncDir: '~/Sync/agents',
        providers: { codex: { enabled: false }, __proto__: { polluted: true } },
      },
    ],
  },
};
const defaults = {
  refreshIntervalSec: 900,
  syncMode: 'Off',
  providers: { claude: { enabled: true }, codex: { enabled: true } },
};
const mergedSettings = context.extractBarConfigSettings(barCfg, defaults);
assert.strictEqual(mergedSettings.refreshIntervalSec, 300);
assert.strictEqual(mergedSettings.syncMode, 'On');
assert.strictEqual(mergedSettings.syncDir, '~/Sync/agents');
assert.strictEqual(context.providerEnabled('claude', mergedSettings), true);
assert.strictEqual(context.providerEnabled('codex', mergedSettings), false);
assert.strictEqual(({}).polluted, undefined);

// 3. Record sanitization, malformed input & array-like JSON DoS protection
assert.strictEqual(context.sanitizeRecord(null, 'claude'), null);
assert.strictEqual(context.sanitizeRecord([], 'claude'), null);
assert.strictEqual(context.sanitizeRecord({ id: '../evil' }, ''), null);

const arrayLikeEvil = {
  id: 'claude',
  name: 'Claude Code',
  limits: { length: 1000000000 },
  accounts: { length: 1000000000 },
  recentDays: { length: 1000000000 },
  activeDates: { length: 1000000000 },
  todayPrompts: Number.NaN,
  totalPrompts: Number.POSITIVE_INFINITY,
  modelUsage: {
    '__proto__': { inputTokens: 999 },
    'claude-sonnet-4-5': { inputTokens: 1200, outputTokens: 300, cacheReadInputTokens: 0, cacheCreationInputTokens: 0 },
  },
};
const sanitizedEvil = context.sanitizeRecord(arrayLikeEvil, 'claude');
assert.strictEqual(sanitizedEvil.id, 'claude');
assert.deepStrictEqual(plain(sanitizedEvil.limits), []);
assert.deepStrictEqual(plain(sanitizedEvil.accounts), []);
assert.deepStrictEqual(plain(sanitizedEvil.recentDays), []);
assert.deepStrictEqual(plain(sanitizedEvil.activeDates), []);
assert.strictEqual(sanitizedEvil.todayPrompts, 0);
assert.strictEqual(sanitizedEvil.totalPrompts, 0);
assert.strictEqual(Object.prototype.hasOwnProperty.call(sanitizedEvil.modelUsage, '__proto__'), false);
assert.strictEqual(sanitizedEvil.modelUsage['claude-sonnet-4-5'].inputTokens, 1200);

// Collection length caps
const hugeLimits = Array.from({ length: 100 }, (_, i) => ({ label: `W${i}`, percent: 0.1 }));
const cappedRec = context.sanitizeRecord({ id: 'claude', limits: hugeLimits }, 'claude');
assert.strictEqual(cappedRec.limits.length, 32);

// 4. Limit windows, model-scoped attachment, expiration & alarm thresholds
const nowMs = Date.parse('2026-12-06T12:00:00Z');
const claudeRec = context.sanitizeRecord({
  id: 'claude',
  name: 'Claude Code',
  tierLabel: 'max',
  limits: [
    { label: 'Session (5-hour)', percent: 0.42, resetsAt: '2026-12-06T15:00:00Z' },
    { label: '7-day weekly', percent: 0.91, resetsAt: '2026-12-10T00:00:00Z' },
    { title: 'Opus Weekly', label: 'Opus', percent: 0.65, resetsAt: '2026-12-10T00:00:00Z' },
    { label: 'Expired (1h)', percent: 0.99, resetsAt: '2026-12-06T11:00:00Z', title: 'Old' },
  ],
}, 'claude');

const windows = context.displayWindows(claudeRec, nowMs);
assert.strictEqual(windows.length, 3);
assert.strictEqual(windows[0].title, 'Session');
assert.strictEqual(windows[1].title, 'Weekly');
assert.strictEqual(windows[1].scoped.length, 1);
assert.strictEqual(windows[1].scoped[0].title, 'Opus');
assert.strictEqual(windows[2].title, 'Old');
assert.strictEqual(windows[2].percent, 0);
assert.strictEqual(windows[2].resetAt, '');

const binding = context.bindingWindow(claudeRec, nowMs);
assert.strictEqual(binding.title, 'Weekly');
assert.strictEqual(binding.percent, 0.91);
assert.strictEqual(context.isProviderAlarming(claudeRec, nowMs), true);

const calmRec = context.sanitizeRecord({
  id: 'codex',
  name: 'Codex',
  limits: [{ label: '5h window', percent: 0.89, resetsAt: '2026-12-06T16:00:00Z' }],
}, 'codex');
assert.strictEqual(context.isProviderAlarming(calmRec, nowMs), false);

// 5. Prepaid balance alarm thresholds (<= 10% remaining of funded)
const lowBal = context.balanceValue({ remaining: 1.0, funded: 10.0, spent: 9.0, currency: 'USD' });
const okBal = context.balanceValue({ remaining: 1.5, funded: 10.0, spent: 8.5, currency: 'USD' });
const noFundBal = context.balanceValue({ remaining: 0.5, funded: 0, spent: 0, currency: 'EUR' });
assert.strictEqual(context.balanceAlarming(lowBal), true);
assert.strictEqual(context.balanceAlarming(okBal), false);
assert.strictEqual(context.balanceAlarming(noFundBal), false);
assert.strictEqual(context.balanceValue({ remaining: -1, funded: 10 }), null);

// 6. Multi-account nearLimit & advisingRetryIds
const multiRec = context.sanitizeRecord({
  id: 'claude',
  retryAdvised: true,
  limits: [{ label: 'Session (5h)', percent: 0.82, resetsAt: '2026-12-06T15:00:00Z' }],
  accountSwitch: { mode: 'auto', threshold: 95 },
  accounts: [
    { id: 'a1', label: 'Primary', active: true, primary: true },
    { id: 'a2', label: 'Work', active: false, primary: false },
  ],
}, 'claude');
assert.strictEqual(context.isNearLimit({ claude: multiRec }, {}), true);
assert.strictEqual(context.isNearLimit({ claude: multiRec }, { providers: { claude: { enabled: false } } }), false);
assert.deepStrictEqual(plain(context.advisingRetryIds({ claude: multiRec }, {})), ['claude']);

// Omarchy 4.6 accountSwitch omits mode and keeps threshold only
const multi46Rec = context.sanitizeRecord({
  id: 'claude',
  limits: [{ label: 'Session (5h)', percent: 0.72, resetsAt: '2026-12-06T15:00:00Z' }],
  accountSwitch: { threshold: 85 },
  accounts: [
    { id: 'a1', label: 'Primary', active: true, primary: true },
    { id: 'a2', label: 'Work', active: false, primary: false },
  ],
}, 'claude');
assert.strictEqual(multi46Rec.accountSwitch.mode, 'manual');
assert.strictEqual(multi46Rec.accountSwitch.threshold, 85);
assert.strictEqual(context.isNearLimit({ claude: multi46Rec }, {}), true);

// 7. Ordering and moveOrder
const ordered = context.moveOrder(['claude', 'codex', 'grok'], ['claude', 'hidden-x', 'codex'], 'grok', 0);
assert.deepStrictEqual(plain(ordered), ['grok', 'claude', 'codex', 'hidden-x']);
assert.strictEqual(context.moveOrder(['claude'], ['claude'], 'claude', 0), null);

// 8. Cross-device snapshot aggregation (device additive vs account max, activeDates union)
const snapNow = new Date('2026-12-06T12:00:00Z');
const agg = context.aggregateSnapshots([
  {
    deviceId: 'laptop',
    providers: {
      claude: {
        providerName: 'Claude Code',
        scope: 'device',
        todayPrompts: 10,
        todayTotalTokens: 5000,
        activeDates: ['2026-12-05', '2026-12-06'],
        recentDays: [{ date: '2026-12-06', messageCount: 5000 }],
        modelUsage: { 'claude-sonnet-4-5': { inputTokens: 3000, outputTokens: 2000 } },
      },
      fireworks: {
        providerName: 'Fireworks',
        scope: 'account',
        todayTotalTokens: 8000,
        activeDates: ['2026-12-06'],
        recentDays: [{ date: '2026-12-06', messageCount: 8000 }],
      },
    },
  },
  {
    deviceId: 'desktop',
    providers: {
      claude: {
        providerName: 'Claude Code',
        scope: 'device',
        todayPrompts: 4,
        todayTotalTokens: 2500,
        activeDates: ['2026-12-04', '2026-12-06'],
        recentDays: [{ date: '2026-12-06', messageCount: 2500 }],
        modelUsage: { 'claude-sonnet-4-5': { inputTokens: 1500, outputTokens: 1000 } },
      },
      fireworks: {
        providerName: 'Fireworks',
        scope: 'account',
        todayTotalTokens: 9000,
        activeDates: ['2026-12-06'],
        recentDays: [{ date: '2026-12-06', messageCount: 9000 }],
      },
    },
  },
], snapNow);
assert.strictEqual(agg.deviceCount, 2);
assert.strictEqual(agg.providers.claude.todayPrompts, 14);
assert.strictEqual(agg.providers.claude.todayTotalTokens, 7500);
assert.strictEqual(agg.providers.claude.activeDays, 3);
assert.strictEqual(agg.providers.claude.modelUsage['claude-sonnet-4-5'].inputTokens, 4500);
// Account-scoped takes max instead of double-counting
assert.strictEqual(agg.providers.fireworks.todayTotalTokens, 9000);

// 9. Formatting & pillSubtitle
assert.strictEqual(context.friendlyModelName('claude-opus-4-8-20260501'), 'Opus 4.8');
assert.strictEqual(context.friendlyModelName('gpt-5-4-codex'), 'GPT 5.4 Codex');
assert.strictEqual(context.friendlyModelName('deepseek-r1'), 'DeepSeek R1');
assert.strictEqual(context.formatTokenCount(2500000), '2.5M');
assert.strictEqual(context.formatTokenCount(1200), '1.2K');

const enabledList = context.buildEnabledProviders({ claude: claudeRec, codex: calmRec }, {}, false, {}, ['codex', 'claude']);
assert.deepStrictEqual(plain(enabledList.map(p => p.providerId)), ['codex', 'claude']);
assert.strictEqual(context.pillSubtitle(enabledList, enabledList, nowMs), 'Claude Code · W/9%');
assert.strictEqual(context.pillSubtitle([], [], nowMs), 'Usage');

// 10. Remaining allowance conversion, inline quota items, dynamic options & two-column compact pill
assert.strictEqual(context.remainingPercent(0.0), 100);
assert.strictEqual(context.remainingPercent(0.45), 55);
assert.strictEqual(context.remainingPercent(0.55), 45);
assert.strictEqual(context.remainingPercent(0.92), 8);
assert.strictEqual(context.remainingPercent(1.4), 0);
assert.strictEqual(context.remainingPercent(-0.2), 100);

const agyRec = context.sanitizeRecord({
  id: 'agy',
  name: 'Antigravity',
  ready: true,
  tierLabel: 'Pro',
  limits: [
    { label: 'Session (5-hour)', title: 'Session', percent: 0.86, resetsAt: '' },
    { label: 'Weekly (7-day)', title: 'Weekly', percent: 0.0, resetsAt: '' },
  ],
}, 'agy');
const codexRec = context.sanitizeRecord({
  id: 'codex',
  name: 'Codex',
  ready: true,
  tierLabel: 'Plus',
  limits: [
    { label: '5h window', percent: 0.55, resetsAt: '2026-12-06T17:00:00Z' },
    { label: 'Weekly (7-day)', percent: 0.22, resetsAt: '2026-12-12T15:00:00Z' },
  ],
}, 'codex');
const noQuotaRec = context.sanitizeRecord({
  id: 'gemini',
  name: 'Gemini',
  ready: true,
  tierLabel: 'Pro',
  limits: [],
}, 'gemini');
const prepaidRec = context.sanitizeRecord({
  id: 'openrouter',
  name: 'OpenRouter',
  ready: true,
  balance: { remaining: 12.5, funded: 50.0, spent: 37.5, currency: 'USD' },
}, 'openrouter');

const allSubs = context.buildEnabledProviders(
  { agy: agyRec, codex: codexRec, claude: claudeRec, gemini: noQuotaRec, openrouter: prepaidRec },
  {},
  false,
  {},
  ['agy', 'codex', 'claude', 'gemini', 'openrouter']
);

const codexInline = plain(context.inlineQuotaItems(allSubs[1], nowMs));
assert.strictEqual(codexInline.length, 2);
assert.strictEqual(codexInline[0].key, 'session');
assert.strictEqual(codexInline[0].shortLabel, '5hr');
assert.strictEqual(codexInline[0].remainingPercent, 45);
assert.strictEqual(codexInline[0].alarming, false);
assert.strictEqual(codexInline[1].key, 'weekly');
assert.strictEqual(codexInline[1].shortLabel, 'Weekly');
assert.strictEqual(codexInline[1].remainingPercent, 78);
assert.strictEqual(codexInline[1].alarming, false);

const claudeInline = plain(context.inlineQuotaItems(allSubs[2], nowMs));
assert.strictEqual(claudeInline[0].remainingPercent, 58);
assert.strictEqual(claudeInline[0].alarming, false);
assert.strictEqual(claudeInline[1].remainingPercent, 9);
assert.strictEqual(claudeInline[1].alarming, true);

// Dynamic provider options reflect detected providers and preserve saved unavailable selection
const provOpts = plain(context.availableProviderOptions(allSubs, 'auto'));
assert.deepStrictEqual(provOpts.values, ['auto', 'agy', 'codex', 'claude', 'gemini', 'openrouter']);
assert.deepStrictEqual(provOpts.labels, ['Automatic (most depleted)', 'Antigravity', 'Codex', 'Claude Code', 'Gemini', 'OpenRouter']);
const provOptsMissing = plain(context.availableProviderOptions(allSubs, 'grok'));
assert.strictEqual(provOptsMissing.values[provOptsMissing.values.length - 1], 'grok');
assert.strictEqual(provOptsMissing.labels[provOptsMissing.labels.length - 1], 'grok (unavailable)');

// Dynamic window options reflect the selected provider's actual windows (including "both" when 5h & Weekly exist)
const codexWinOpts = plain(context.availableWindowOptions(allSubs, 'codex', 'auto', nowMs));
assert.deepStrictEqual(codexWinOpts.values, ['auto', 'session', 'weekly', 'both']);
assert.deepStrictEqual(codexWinOpts.labels, ['Most depleted', '5-hour / Session', 'Weekly', 'Both (5h & Weekly)']);
const prepaidWinOpts = plain(context.availableWindowOptions(allSubs, 'openrouter', 'auto', nowMs));
assert.deepStrictEqual(prepaidWinOpts.values, ['auto', 'balance']);
const geminiWinOpts = plain(context.availableWindowOptions(allSubs, 'gemini', 'weekly', nowMs));
assert.deepStrictEqual(geminiWinOpts.values, ['auto', 'weekly']);
assert.strictEqual(geminiWinOpts.labels[1], 'Weekly (unavailable)');

// Structured two-column pillDisplay & pillSubtitle across provider & window selections
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'codex', 'session')), { provider: 'Codex', usage: '5h/45%', text: 'Codex · 5h/45%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'codex', 'weekly')), { provider: 'Codex', usage: 'W/78%', text: 'Codex · W/78%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'codex', 'both')), { provider: 'Codex', usage: '5h/45% - W/78%', text: 'Codex · 5h/45% - W/78%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'codex', 'auto')), { provider: 'Codex', usage: '5h/45%', text: 'Codex · 5h/45%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'agy', 'session')), { provider: 'Antigravity', usage: '5h/14%', text: 'Antigravity · 5h/14%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'agy', 'weekly')), { provider: 'Antigravity', usage: 'W/100%', text: 'Antigravity · W/100%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'agy', 'both')), { provider: 'Antigravity', usage: '5h/14% - W/100%', text: 'Antigravity · 5h/14% - W/100%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'openrouter', 'balance')), { provider: 'OpenRouter', usage: '$12.50', text: 'OpenRouter · $12.50' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'auto', 'session')), { provider: 'Antigravity', usage: '5h/14%', text: 'Antigravity · 5h/14%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'auto', 'weekly')), { provider: 'Claude Code', usage: 'W/9%', text: 'Claude Code · W/9%' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'auto', 'both')), { provider: 'Claude Code', usage: '5h/58% - W/9%', text: 'Claude Code · 5h/58% - W/9%' });

// "both" never silently substitutes single-window or unrelated (Monthly / Spend) windows
const singleOnly = context.buildEnabledProviders({ codex: calmRec }, {}, false, {}, ['codex']);
assert.deepStrictEqual(plain(context.pillDisplay(singleOnly, singleOnly, nowMs, 'codex', 'both')), { provider: 'Codex · 5h & Weekly unavailable', usage: '', text: 'Codex · 5h & Weekly unavailable' });
assert.deepStrictEqual(plain(context.pillDisplay(singleOnly, singleOnly, nowMs, 'auto', 'both')), { provider: '5h & Weekly unavailable', usage: '', text: '5h & Weekly unavailable' });

const unrelatedRec = context.sanitizeRecord({
  id: 'cursor',
  name: 'Cursor',
  ready: true,
  tierLabel: 'Pro',
  limits: [
    { label: 'Monthly allowance', title: 'Monthly', percent: 0.3, resetsAt: '2026-12-31T00:00:00Z' },
    { label: 'Spend limit', title: 'Spend limit', percent: 0.6, resetsAt: '2026-12-31T00:00:00Z' },
  ],
}, 'cursor');
const unrelatedOnly = context.buildEnabledProviders({ cursor: unrelatedRec }, {}, false, {}, ['cursor']);
assert.deepStrictEqual(plain(context.pillDisplay(unrelatedOnly, unrelatedOnly, nowMs, 'cursor', 'both')), { provider: 'Cursor · 5h & Weekly unavailable', usage: '', text: 'Cursor · 5h & Weekly unavailable' });
assert.deepStrictEqual(plain(context.pillDisplay(unrelatedOnly, unrelatedOnly, nowMs, 'auto', 'both')), { provider: '5h & Weekly unavailable', usage: '', text: '5h & Weekly unavailable' });

// Representative corrected upstream AGY collector schema (Gemini primary + scoped Claude/GPT)
const agyCorrectedRec = context.sanitizeRecord({
  id: 'agy',
  name: 'Antigravity',
  ready: true,
  tierLabel: 'Pro',
  limitsStale: false,
  limitsFetchedAt: nowMs,
  limits: [
    { label: 'Session (5-hour)', title: 'Session', percent: 0.0645, resetsAt: '2026-12-06T17:00:00+00:00' },
    { label: 'Weekly (7-day)', title: 'Weekly', percent: 0.2716, resetsAt: '2026-12-13T12:00:00+00:00' },
    { label: 'Claude/GPT Session', title: 'Claude/GPT Session', percent: 0.15, resetsAt: '2026-12-06T17:00:00+00:00' },
    { label: 'Claude/GPT Weekly', title: 'Claude/GPT Weekly', percent: 0.05, resetsAt: '2026-12-13T12:00:00+00:00' },
  ],
}, 'agy');
const agyCorrectedList = context.buildEnabledProviders({ agy: agyCorrectedRec }, {}, false, {}, ['agy']);
const agyCorrectedInline = plain(context.inlineQuotaItems(agyCorrectedList[0], nowMs));
assert.strictEqual(agyCorrectedInline.length, 2);
assert.strictEqual(agyCorrectedInline[0].remainingPercent, 94);
assert.strictEqual(agyCorrectedInline[0].scoped.length, 1);
assert.strictEqual(agyCorrectedInline[0].scoped[0].title, 'Claude/GPT');
assert.strictEqual(agyCorrectedInline[1].remainingPercent, 73);
assert.strictEqual(agyCorrectedInline[1].scoped.length, 1);
assert.deepStrictEqual(plain(context.pillDisplay(agyCorrectedList, agyCorrectedList, nowMs, 'agy', 'session')), { provider: 'Antigravity', usage: '5h/94%', text: 'Antigravity · 5h/94%' });
assert.deepStrictEqual(plain(context.pillDisplay(agyCorrectedList, agyCorrectedList, nowMs, 'agy', 'weekly')), { provider: 'Antigravity', usage: 'W/73%', text: 'Antigravity · W/73%' });
assert.deepStrictEqual(plain(context.pillDisplay(agyCorrectedList, agyCorrectedList, nowMs, 'agy', 'both')), { provider: 'Antigravity', usage: '5h/94% - W/73%', text: 'Antigravity · 5h/94% - W/73%' });
assert.deepStrictEqual(plain(context.pillDisplay(agyCorrectedList, agyCorrectedList, nowMs, 'agy', 'auto')), { provider: 'Antigravity', usage: 'W/73%', text: 'Antigravity · W/73%' });

// Missing / unavailable quota never fabricates % or silently substitutes another window
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'codex', 'monthly')), { provider: 'Codex · Monthly unavailable', usage: '', text: 'Codex · Monthly unavailable' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'gemini', 'auto')), { provider: 'Gemini · Quota unavailable', usage: '', text: 'Gemini · Quota unavailable' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'gemini', 'both')), { provider: 'Gemini · 5h & Weekly unavailable', usage: '', text: 'Gemini · 5h & Weekly unavailable' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'gemini', 'session')), { provider: 'Gemini · 5h unavailable', usage: '', text: 'Gemini · 5h unavailable' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'grok', 'auto')), { provider: 'grok · Unavailable', usage: '', text: 'grok · Unavailable' });
assert.deepStrictEqual(plain(context.pillDisplay(allSubs, allSubs, nowMs, 'auto', 'monthly')), { provider: 'Monthly unavailable', usage: '', text: 'Monthly unavailable' });

// Alarming stays true across all monitored providers independently of selected pill subtitle
assert.strictEqual(context.anyAlarming(allSubs, nowMs), true);
assert.strictEqual(context.pillSubtitle(allSubs, allSubs, nowMs, 'codex', 'weekly'), 'Codex · W/78%');

// qmlList accepts Qt QVariantList-like sequences (non-enumerable length) while rejecting JSON DoS payloads
const qVariantLike = { 0: { label: 'Session (5-hour)', percent: 0.4, resetsAt: '' } };
Object.defineProperty(qVariantLike, 'length', { value: 1, enumerable: false });
const qVariantInline = plain(context.inlineQuotaItems({ limits: qVariantLike }, nowMs));
assert.strictEqual(qVariantInline.length, 1);
assert.strictEqual(qVariantInline[0].remainingPercent, 60);
assert.deepStrictEqual(plain(context.inlineQuotaItems({ limits: { length: 1000000000 } }, nowMs)), []);

// Auth paste validation bounds length and rejects multiline/control characters (Finding #10)
assert.strictEqual(context.safeAuthPaste('  ABCD-1234  '), 'ABCD-1234');
assert.strictEqual(context.safeAuthPaste('a'.repeat(context.MAX_AUTH_PASTE_CHARS)), 'a'.repeat(context.MAX_AUTH_PASTE_CHARS));
assert.strictEqual(context.safeAuthPaste('a'.repeat(context.MAX_AUTH_PASTE_CHARS + 1)), '');
assert.strictEqual(context.safeAuthPaste('line1\nline2'), '');
assert.strictEqual(context.safeAuthPaste('code\r\n'), '');
assert.strictEqual(context.safeAuthPaste('code\tmore'), '');
assert.strictEqual(context.safeAuthPaste('code\x00null'), '');
assert.strictEqual(context.safeAuthPaste('code\x1b[31m'), '');
assert.strictEqual(context.safeAuthPaste('code\u2028sep'), '');
assert.strictEqual(context.safeAuthPaste('code\u2029sep'), '');
assert.strictEqual(context.safeAuthPaste('   '), '');
assert.strictEqual(context.safeAuthPaste(null), '');

console.log('Agents model tests passed');
