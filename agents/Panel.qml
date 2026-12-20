import QtQuick
import QtQuick.Controls
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  property bool destroying: false
  moduleName: "omarchy.agents"
  ipcTarget: ""
  manageIpc: false

  property var backend: null
  property bool viewActive: false
  readonly property real preferredContentHeight: column.implicitHeight
  signal backRequested()
  signal closeRequested()

  onViewActiveChanged: {
    if (viewActive) controller.show()
    else controller.hide()
  }

  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property color surface: bar ? bar.background : Commons.Color.popups.background
  readonly property color track: Style.selectedFillFor(foreground, Commons.Color.accent)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property string barGlyph: "󱚣"

  readonly property var providers: backend ? backend.subscribedProviders : []
  readonly property var enabledProviders: backend ? backend.enabledProviders : []
  readonly property double nowMs: backend ? backend.nowMs : Date.now()

  readonly property var addProviders: backend ? backend.addProviders : []
  readonly property string addStage: backend ? backend.addStage : ""
  readonly property string addProvider: backend ? backend.addProvider : ""
  readonly property var addChecks: backend ? backend.addChecks : ({})
  readonly property string addStatus: backend ? backend.addStatus : ""
  readonly property string addCode: backend ? backend.addCode : ""
  readonly property string addUrl: backend ? backend.addUrl : ""
  readonly property bool addNeedsPaste: backend ? backend.addNeedsPaste : false
  readonly property string addResult: backend ? backend.addResult : ""
  readonly property bool backendAvailable: backend ? backend.available : false
  readonly property bool accountUseAvailable: backend ? backend.accountUseAvailable : false
  readonly property bool accountRenameAvailable: backend ? backend.accountRenameAvailable : false
  readonly property bool accountModeAvailable: backend ? backend.accountModeAvailable : false
  readonly property bool accountThresholdAvailable: backend ? backend.accountThresholdAvailable : false
  readonly property bool agentMakeAvailable: backend ? backend.agentMakeAvailable : false

  property bool cursorActive: false
  property int keyRow: 0
  property int keyColumn: 0
  property string dragProviderId: ""
  property int dragTarget: -1
  property int editingCount: 0
  readonly property bool renaming: editingCount > 0

  readonly property var accountEntries: {
    var out = []
    for (var i = 0; i < providers.length; i++) {
      var list = providerAccounts(providers[i])
      if (list.length < 2) continue
      for (var j = 0; j < list.length; j++) out.push({ provider: providers[i], account: list[j] })
    }
    return out
  }

  readonly property var pickedEntry: keyTarget && ["account", "autoswitch", "signin"].indexOf(keyTarget.kind) >= 0
    ? accountEntries[keyTarget.index] || null
    : null

  readonly property bool anySignedIn: {
    for (var id in addChecks)
      if (addChecks[id] === "additional") return true
    return false
  }
  readonly property bool blankSlate: enabledProviders.length === 0 && !anySignedIn
  readonly property bool picking: addStage === "pick" || (blankSlate && addStage === "")
  readonly property bool addButtonShown: !blankSlate || !picking
  readonly property string addHeading: picking || addProvider === ""
    ? (blankSlate
      ? tr(["agents.setUpTitle", "agents.addTitle", "agents.addAccount"], "Set up your agent")
      : tr(["agents.addTitle", "agents.addAccount"], "Add an agent"))
    : tr("agents.addProviderAccount", "Add a %1 account").arg(backend ? backend.addProviderName(addProvider) : addProvider)

  readonly property var keyRows: {
    var rows = []
    var heroRow = []
    if (addButtonShown) heroRow.push({ kind: "add", index: 0 })
    if (addStage === "") heroRow.push({ kind: "launch", index: 0 })
    if (heroRow.length > 0) rows.push(heroRow)
    if (picking) {
      var choices = []
      for (var k = 0; k < addProviders.length; k++) choices.push({ kind: "choice", index: k })
      rows.push(choices)
    } else if (addStage === "") {
      var entry = 0
      for (var p = 0; p < providers.length; p++) {
        var accounts = providerAccounts(providers[p])
        var providerRow = [{ kind: "provider", index: p }]
        if (accounts.length >= 2 && !accountModeAvailable && accountThresholdAvailable)
          providerRow.push({ kind: "threshold", index: p })
        rows.push(providerRow)
        if (accounts.length < 2) {
          if (needsSignIn(providers[p])) rows.push([{ kind: "providerSignin", index: p }])
          continue
        }
        for (var a = 0; a < accounts.length; a++, entry++) {
          var row = []
          if (needsSignIn(accounts[a])) row.push({ kind: "signin", index: entry })
          if (!accounts[a].active) {
            if (accountModeAvailable) row.push({ kind: "autoswitch", index: entry })
            if (accountUseAvailable) row.push({ kind: "account", index: entry })
          }
          if (row.length > 0) rows.push(row)
        }
      }
      if (!blankSlate) {
        var tiles = []
        for (var j = 0; j < starterPrompts.length; j++) tiles.push({ kind: "starter", index: j })
        rows.push(tiles)
      }
    }
    return rows
  }

  readonly property var keyTarget: {
    if (!cursorActive || keyRow < 0 || keyRow >= keyRows.length) return null
    var row = keyRows[keyRow]
    return row[Math.min(keyColumn, row.length - 1)]
  }

  function tr(keys, fallback) { return Model.translate(Commons.I18n, keys, fallback) }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)) }
  function alpha(c, a) { return Qt.rgba(c.r, c.g, c.b, a) }
  function providerAccounts(p) { return p && p.accounts && p.accounts.length > 0 ? p.accounts : [] }

  function hasKey(kind, index) {
    return !!keyTarget && keyTarget.kind === kind && keyTarget.index === (index || 0)
  }

  function pointAt(kind, index) {
    for (var r = 0; r < keyRows.length; r++) {
      for (var c = 0; c < keyRows[r].length; c++) {
        if (keyRows[r][c].kind === kind && keyRows[r][c].index === (index || 0)) {
          keyRow = r
          keyColumn = c
          cursorActive = true
          return
        }
      }
    }
  }

  function moveKey(dx, dy) {
    if (keyRows.length === 0) return
    if (!cursorActive) {
      keyRow = clamp(keyRow, 0, keyRows.length - 1)
      keyColumn = 0
      cursorActive = true
      return
    }
    if (dy !== 0) {
      keyRow = clamp(keyRow + dy, 0, keyRows.length - 1)
      var row = keyRows[keyRow]
      var use = -1
      for (var c = 0; c < row.length; c++) if (row[c].kind === "account") use = c
      keyColumn = use >= 0 ? use : Math.min(keyColumn, row.length - 1)
    } else if (dx !== 0) {
      keyColumn = clamp(Math.min(keyColumn, keyRows[keyRow].length - 1) + dx, 0, keyRows[keyRow].length - 1)
    }
  }

  function providerIndexOfKey() {
    var target = keyTarget
    if (!target) return -1
    if (target.kind === "provider" || target.kind === "providerSignin" || target.kind === "threshold") return target.index
    if (["account", "autoswitch", "signin"].indexOf(target.kind) < 0) return -1
    var entry = accountEntries[target.index]
    return entry ? providers.indexOf(entry.provider) : -1
  }

  Component.onDestruction: {
    destroying = true
    phraseSwap.stop()
  }

  function reorderProvider(dy) {
    if (!backend) return
    var from = providerIndexOfKey()
    if (from < 0) return
    var to = clamp(from + dy, 0, providers.length - 1)
    if (to === from) return
    backend.moveProvider(providers[from].providerId, to)
    Qt.callLater(function() { if (root && !root.destroying) pointAt("provider", to) })
  }

  function dragProviderOver(y) {
    for (var i = 0; i < providerSections.count; i++) {
      var item = providerSections.itemAt(i)
      if (item && y >= item.y && y < item.y + item.height) {
        dragTarget = i
        return
      }
    }
  }

  function dropProvider() {
    var id = dragProviderId
    var to = dragTarget
    dragProviderId = ""
    dragTarget = -1
    if (!backend || id === "" || to < 0) return
    backend.moveProvider(id, to)
    Qt.callLater(function() { if (root && !root.destroying) pointAt("provider", to) })
  }

  function revealItem(item) {
    if (!item || !panelFlick.interactive) return
    var top = item.mapToItem(column, 0, 0).y
    var margin = Style.space(12)
    if (top - margin < panelFlick.contentY)
      panelFlick.contentY = Math.max(0, top - margin)
    else if (top + item.height + margin > panelFlick.contentY + panelFlick.height)
      panelFlick.contentY = Math.min(panelFlick.contentHeight - panelFlick.height, top + item.height + margin - panelFlick.height)
  }

  function focusKeys() {
    if (opened) keyCatcher.forceActiveFocus()
  }

  function resetKeys() {
    cursorActive = false
    keyRow = 0
    keyColumn = 0
    Qt.callLater(function() { if (root && !root.destroying && picking) pointAt("choice", 0) })
  }

  onAddStageChanged: {
    phraseSwap.stop()
    hero.metaOpacity = 1.0
    resetKeys()
  }

  onPickingChanged: resetKeys()

  onBlankSlateChanged: {
    if (!blankSlate && backend && backend.addStage === "done") backend.addStage = ""
  }

  onOpenedChanged: {
    if (opened) {
      if (backend && backend.addStage !== "running") backend.addStage = ""
      resetKeys()
      if (backend && enabledProviders.length === 0) backend.checkAccounts()
      panelFlick.contentY = 0
      Qt.callLater(function() { if (root && !root.destroying && root.opened && keyCatcher) keyCatcher.forceActiveFocus() })
    } else {
      phraseSwap.stop()
      hero.metaOpacity = 1.0
      dragProviderId = ""
      dragTarget = -1
    }
  }

  // ---------------------------------------------------------------- actions

  readonly property var starterPrompts: [
    { glyph: "󰏘", kind: "theme", label: Commons.I18n.t("agents.theme"), prompt: "Make me a new Omarchy theme. Ask me what look or inspiration I have in mind, then build it following the omarchy-make-theme skill and switch to it." },
    { glyph: "󰐱", kind: "plugin", label: Commons.I18n.t("agents.plugin"), prompt: "Make me a new Omarchy shell plugin. Ask me what I'd like it to do, then build it following the omarchy-make-plugin skill and enable it." },
    { glyph: "󰣆", kind: "app", label: Commons.I18n.t("agents.app"), prompt: "Make me a new app for my Omarchy desktop. Ask me what it should do, then build it following the omarchy-make-app skill and install it so it shows up in the app launcher." }
  ]

  function refreshNow() { if (backend) backend.refreshAll(true) }
  function addAccount() { if (backend) backend.addAccount() }
  function chooseAddProvider(id) { if (backend) backend.chooseAddProvider(id) }
  function startAdd(label) { if (backend) backend.startAdd(label) }
  function cancelAdd() { if (backend) backend.cancelAdd(); focusKeys() }
  function submitPaste(code) { if (backend) backend.submitPaste(code) }
  function reopenSignIn() { if (backend) backend.reopenSignIn() }
  function signInAgain(p, account) { if (backend) backend.signInAgain(p, account) }
  function renameAccount(p, account, label) { if (backend) backend.renameAccount(p, account, label) }
  function useAccount(p, account) { if (backend) backend.useAccount(p, account) }
  function setSwitchMode(p, mode) { if (backend) backend.setSwitchMode(p, mode) }
  function setSwitchThreshold(p, threshold) { if (backend) backend.setSwitchThreshold(p, threshold) }

  function launchAgent() {
    Quickshell.execDetached(["omarchy-agent", "--pick"])
    root.closeRequested()
  }

  function startPrompt(starter) {
    var cmd = typeof starter === "string"
      ? (starter !== "" ? ["omarchy-agent-prompt", starter] : [])
      : Model.starterCommand(starter, root.agentMakeAvailable)
    if (cmd.length === 0) return
    root.closeRequested()
    Quickshell.execDetached(cmd)
  }

  function autoSwitchFor(p) {
    return root.accountModeAvailable && !!p && !!p.accountSwitch && p.accountSwitch.mode === "auto"
  }

  function switchThreshold(p) {
    return p && p.accountSwitch ? Number(p.accountSwitch.threshold || 95) : 95
  }

  function toggleSwitchMode() {
    if (!root.accountModeAvailable) return
    var p = pickedEntry ? pickedEntry.provider : (accountEntries.length > 0 ? accountEntries[0].provider : null)
    if (p) setSwitchMode(p, autoSwitchFor(p) ? "manual" : "auto")
  }

  function activateSelection() {
    var target = keyTarget
    if (!target) refreshNow()
    else if (target.kind === "add") addStage !== "" ? cancelAdd() : addAccount()
    else if (target.kind === "choice") chooseAddProvider(addProviders[target.index].providerId)
    else if (target.kind === "launch") launchAgent()
    else if (target.kind === "starter") startPrompt(starterPrompts[target.index])
    else if (target.kind === "threshold") {
      var sectionItem = providerSections.itemAt(target.index)
      if (sectionItem && typeof sectionItem.startThresholdEdit === "function") sectionItem.startThresholdEdit()
    }
    else if (target.kind === "providerSignin") signInAgain(providers[target.index], null)
    else if (target.kind === "signin") signInAgain(pickedEntry.provider, pickedEntry.account)
    else if (target.kind === "autoswitch" && root.accountModeAvailable) setSwitchMode(pickedEntry.provider, autoSwitchFor(pickedEntry.provider) ? "manual" : "auto")
    else if (target.kind === "account" && root.accountUseAvailable && pickedEntry && !pickedEntry.account.active) useAccount(pickedEntry.provider, pickedEntry.account)
  }

  function isPicked(p, account) {
    return !!pickedEntry && !!p && !!account
      && pickedEntry.provider.providerId === p.providerId && pickedEntry.account.id === account.id
  }

  // ------------------------------------------------------------- formatting

  function supportsSignIn(p) {
    for (var i = 0; i < addProviders.length; i++)
      if (p && addProviders[i].providerId === p.providerId) return true
    return false
  }

  function needsSignIn(item) {
    if (item && item.providerId && !supportsSignIn(item)) return false
    var status = String(item && item.usageStatusText || "")
    return status === "Sign-in expired" || status === "Waiting for auth"
  }

  function usageNote(item) {
    if (!item || needsSignIn(item)) return ""
    var status = String(item.usageStatusText || "")
    var stale = item.limitsStale === true || item.stale === true
    if (status === "" && !(stale && String(item.authHelpText || "") !== "")) return ""
    return helpDisplayText(item.authHelpText) || statusDisplayText(status)
  }

  function accountDetail(account) {
    var parts = []
    if (String(account.plan || "") !== "") parts.push(account.plan)
    if (account.resetCredits && Number(account.resetCredits.available) > 0)
      parts.push(freeResetsText(Number(account.resetCredits.available)))
    return parts.join(" · ")
  }

  function resetCreditsText(credits) {
    if (!credits || !(Number(credits.available) > 0)) return ""
    var count = Number(credits.available)
    var expires = new Date(String(credits.nextExpiresAt || "")).getTime()
    if (isFinite(expires) && expires > nowMs) {
      return Commons.I18n.tn("agents.freeResetsExpires", count)
        .arg(Commons.I18n.formatNumber(count)).arg(formatDuration(expires - nowMs))
    }
    return freeResetsText(count)
  }

  function freeResetsText(count) {
    return Commons.I18n.tn("agents.freeResets", count).arg(Commons.I18n.formatNumber(count))
  }

  function planLabel(p) {
    var tier = String(p && p.tierLabel || "")
    if (tier === "Prepaid") return Commons.I18n.t("agents.tierPrepaid")
    return tier === "" ? "" : tier.charAt(0).toUpperCase() + tier.slice(1)
  }

  function displayWindows(p) {
    return Model.displayWindows(p, nowMs)
  }

  function inlineQuotaItems(p) {
    return Model.inlineQuotaItems(p, nowMs)
  }

  function quotaTooltipText(items, stale, fetchedAt, credits) {
    var lines = []
    for (var i = 0; i < items.length; i++) {
      var item = items[i]
      var rem = Commons.I18n.formatNumber(item.remainingPercent)
      var resetMs = resetMsFor(item.window)
      var line = item.shortLabel + ": " + rem + "% remaining"
      if (resetMs > 0) line += " · resets in " + formatDuration(resetMs)
      lines.push(line)
      for (var s = 0; s < item.scoped.length; s++) {
        var sc = item.scoped[s]
        var scRem = Commons.I18n.formatNumber(Model.remainingPercent(sc.percent))
        lines.push("  " + sc.title + ": " + scRem + "% remaining (" + item.shortLabel + ")")
      }
    }
    if (stale) {
      lines.push(fetchedAt > 0 && nowMs - fetchedAt > 60000
        ? Commons.I18n.t("agents.lastUpdatedAgo").arg(formatDuration(nowMs - fetchedAt))
        : fetchedAt > 0 ? Commons.I18n.t("agents.lastUpdatedJustNow") : Commons.I18n.t("agents.lastUpdatedUnknown"))
    }
    var creditsLine = resetCreditsText(credits)
    if (creditsLine !== "") lines.push(creditsLine)
    return lines.join("\n")
  }

  function resetMsFor(w) {
    if (!w || w.resetAt === "") return -1
    var ms = new Date(w.resetAt).getTime()
    return isFinite(ms) ? ms - nowMs : -1
  }

  function formatDuration(ms) {
    if (!(ms > 0)) return Commons.I18n.t("agents.durationNow")
    var minutes = Math.floor(ms / 60000)
    var hours = Math.floor(minutes / 60)
    var days = Math.floor(hours / 24)
    if (days > 0) return Commons.I18n.t("agents.durationDaysHours").arg(Commons.I18n.formatNumber(days)).arg(Commons.I18n.formatNumber(hours % 24))
    if (hours > 0) return Commons.I18n.t("agents.durationHoursMinutes").arg(Commons.I18n.formatNumber(hours)).arg(Commons.I18n.formatNumber(minutes % 60))
    return Commons.I18n.t("agents.durationMinutes").arg(Commons.I18n.formatNumber(Math.max(1, minutes)))
  }

  function windowDisplayTitle(title) {
    var value = String(title || "")
    if (value === "Session") return Commons.I18n.t("agents.windowSession")
    if (value === "Weekly") return Commons.I18n.t("agents.windowWeekly")
    if (value === "Monthly") return Commons.I18n.t("agents.windowMonthly")
    if (value === "Spend limit") return Commons.I18n.t("agents.windowSpendLimit")
    if (value === "Limit") return Commons.I18n.t("agents.windowLimit")
    var part = Model.scopedPart(value)
    if (part && part.window === "Session") return Commons.I18n.t("agents.modelSession").arg(part.model)
    if (part && part.window === "Weekly") return Commons.I18n.t("agents.modelWeekly").arg(part.model)
    if (part && part.window === "Monthly") return Commons.I18n.t("agents.modelMonthly").arg(part.model)
    return value
  }

  function scopedAllowanceText(scoped, windowTitle) {
    var percent = Commons.I18n.formatNumber(Math.round(scoped.percent * 100))
    var value = String(windowTitle || "")
    if (value === "Session") return Commons.I18n.t("agents.scopedSession").arg(scoped.title).arg(percent)
    if (value === "Weekly") return Commons.I18n.t("agents.scopedWeekly").arg(scoped.title).arg(percent)
    if (value === "Monthly") return Commons.I18n.t("agents.scopedMonthly").arg(scoped.title).arg(percent)
    return Commons.I18n.t("agents.scopedOther").arg(scoped.title).arg(percent).arg(windowDisplayTitle(value))
  }

  function statusDisplayText(status) {
    var value = String(status || "")
    if (value === "Balance unavailable") return Commons.I18n.t("agents.balanceUnavailable")
    if (value === "Out of credits") return Commons.I18n.t("agents.outOfCredits")
    var limits = value.match(/^(.+) limits unavailable$/)
    if (limits) return Commons.I18n.t("agents.providerLimitsUnavailable").arg(limits[1])
    var provider = value.match(/^(.+) unavailable$/)
    if (provider) return Commons.I18n.t("agents.providerUnavailable").arg(provider[1])
    if (value === "Sign-in expired") return Commons.I18n.t("agents.signInExpired")
    if (value === "Waiting for auth") return Commons.I18n.t("agents.waitingForAuth")
    if (value === "Limits paused") return Commons.I18n.t("agents.limitsPaused")
    return value
  }

  function helpDisplayText(text) {
    var value = String(text || "")
    switch (value) {
    case "Run `claude auth login` to restore authoritative usage.":
      return Commons.I18n.t("agents.helpRunToRestoreUsage").arg("`claude auth login`")
    case "Run `codex login` to authenticate.":
      return Commons.I18n.t("agents.helpRunToAuthenticate").arg("`codex login`")
    case "Start Grok, or run `grok login`, to sign in.":
      return Commons.I18n.t("agents.helpStartOrRunToSignIn").arg("Grok").arg("`grok login`")
    case "Start Grok to see its limits; signing in again is not needed.":
      return Commons.I18n.t("agents.helpStartToSeeLimits").arg("Grok")
    case "Grok's saved sign-in expired. Start Grok to refresh it.":
      return Commons.I18n.t("agents.helpSignInExpired").arg("Grok")
    case "Set FIREWORKS_API_KEY, run `firectl set-api-key`, or sign in to Fireworks in pi or opencode.":
      return Commons.I18n.t("agents.helpFireworksSignIn").arg("FIREWORKS_API_KEY").arg("`firectl set-api-key`")
    case "codex not found in PATH":
      return Commons.I18n.t("agents.helpNotInPath").arg("codex")
    case "Fireworks usage scan failed":
      return Commons.I18n.t("agents.helpScanFailed").arg("Fireworks")
    }
    return value
  }

  function balanceAlarming(b) { return Model.balanceAlarming(b) }

  function formatMoney(value, currency) {
    var amount = Number(value)
    if (!isFinite(amount)) amount = 0
    return Model.currencyPrefix(currency) + Commons.I18n.formatNumber(amount, 2)
  }

  function balanceDetailText(b) {
    if (!b || !(b.funded > 0)) return ""
    var spent = formatMoney(b.spent, b.currency)
    var funded = formatMoney(b.funded, b.currency)
    return b.estimated
      ? tr("agents.balanceSpentEstimated", "≈ %1 of %2 spent").arg(spent).arg(funded)
      : tr("agents.balanceSpent", "%1 of %2 spent").arg(spent).arg(funded)
  }

  readonly property var summaryPhrases: {
    var rev = backend ? backend.dataRevision : 0
    var stats = Model.summaryStats(enabledProviders, Commons.I18n.t("agents.unknownModel"))
    var phrases = []
    if (stats.weekTokens > 0) phrases.push(Commons.I18n.tn("agents.tokensThisWeek", stats.weekTokens).arg(Model.formatTokenCount(stats.weekTokens, Commons.I18n.formatNumber)))
    if (stats.todayTokens > 0) phrases.push(Commons.I18n.tn("agents.tokensToday", stats.todayTokens).arg(Model.formatTokenCount(stats.todayTokens, Commons.I18n.formatNumber)))
    if (stats.topModel !== "") phrases.push(Commons.I18n.t("agents.mostlyModel").arg(stats.topModel))
    if (stats.busiestDay !== "") phrases.push(Commons.I18n.t("agents.busiestDay").arg(dayName(stats.busiestDay)))
    if (stats.prompts > 0) phrases.push(Commons.I18n.tn("agents.promptsToday", stats.prompts).arg(Commons.I18n.formatNumber(stats.prompts)))
    if (stats.sessions > 0) phrases.push(Commons.I18n.tn("agents.sessionsToday", stats.sessions).arg(Commons.I18n.formatNumber(stats.sessions)))
    return phrases
  }
  property int phraseIndex: 0
  property string shownPhrase: ""
  readonly property string heroPhrase: !backendAvailable
    ? "Unavailable"
    : (addStage !== "" || blankSlate
      ? addHeading
      : (shownPhrase !== "" ? shownPhrase : tr(["agents.letsMakeSomethingCool", "agents.subscriptions"], "Subscriptions")))

  function showPhrase() {
    var n = summaryPhrases.length
    shownPhrase = n > 0 ? summaryPhrases[phraseIndex % n] : ""
  }

  onSummaryPhrasesChanged: if (shownPhrase === "" || summaryPhrases.length <= 1) showPhrase()

  Connections {
    target: Commons.I18n
    function onStringsChanged() { Qt.callLater(function() { if (root && !root.destroying) root.showPhrase() }) }
  }

  function dayName(date) {
    var parsed = new Date(String(date || "") + "T00:00:00")
    if (isNaN(parsed.getTime())) return String(date || "")
    return Qt.locale(Commons.I18n.formatLocale).dayName([7, 1, 2, 3, 4, 5, 6][parsed.getDay()])
  }

  function footerText() {
    if (!backend) return ""
    if (backend.actionError !== "") return backend.actionError
    if (backend.syncStatusText !== "") return backend.syncStatusText
    for (var i = 0; i < enabledProviders.length; i++) {
      var count = Number(enabledProviders[i].syncDeviceCount || 0)
      if (enabledProviders[i].syncEnabled && count > 0)
        return Commons.I18n.tn("agents.merged", count).arg(Commons.I18n.formatNumber(count))
    }
    return ""
  }

  function colorChannelLuminance(value) {
    var channel = Number(value)
    if (!isFinite(channel)) return 0
    return channel <= 0.03928 ? channel / 12.92 : Math.pow((channel + 0.055) / 1.055, 2.4)
  }

  function colorLuminance(color) {
    return 0.2126 * colorChannelLuminance(color.r)
      + 0.7152 * colorChannelLuminance(color.g)
      + 0.0722 * colorChannelLuminance(color.b)
  }

  function iconCandidatesForProvider(p, surfaceColor) {
    if (!p || !backend) return []
    var isLight = colorLuminance(surfaceColor || Commons.Color.background) >= 0.5
    return Model.iconAssetCandidates(p.providerId, backend.pluginDir, isLight)
  }

  Timer {
    interval: 2800
    running: root.opened && root.backendAvailable && root.summaryPhrases.length > 1 && root.addStage === "" && !root.blankSlate
    repeat: true
    onTriggered: phraseSwap.restart()
  }

  SequentialAnimation {
    id: phraseSwap
    PropertyAnimation {
      target: hero; property: "metaOpacity"
      to: 0.0; duration: Style.duration(150); easing.type: Easing.OutCubic
    }
    ScriptAction {
      script: {
        root.phraseIndex = (root.phraseIndex + 1) % Math.max(1, root.summaryPhrases.length)
        root.showPhrase()
      }
    }
    PropertyAnimation {
      target: hero; property: "metaOpacity"
      to: 1.0; duration: Style.duration(200); easing.type: Easing.OutCubic
    }
  }

  // ------------------------------------------------------------- view tree

  PanelKeyCatcher {
    id: keyCatcher
    anchors.fill: parent
    reorderable: root.backendAvailable && root.addStage === "" && !root.renaming
    onReorderRequested: function(dy) { root.reorderProvider(dy) }
    onMoveRequested: function(dx, dy) {
      if (!root.backendAvailable) return
      if (root.addStage === "" || root.picking) root.moveKey(dx, dy)
      else if (dy !== 0)
        panelFlick.contentY = root.clamp(panelFlick.contentY + dy * Style.space(56), 0,
                                         Math.max(0, panelFlick.contentHeight - panelFlick.height))
    }
    onActivateRequested: if (root.backendAvailable) root.activateSelection()
    onCloseRequested: {
      if (root.addStage !== "") root.cancelAdd()
      else root.backRequested()
    }
    onTextKey: function(t) {
      if (!root.backendAvailable) return
      if (t === "r" || t === "R") root.refreshNow()
      else if ((t === "m" || t === "M") && root.accountModeAvailable) root.toggleSwitchMode()
      else if (root.addStage === "" && t >= "1" && t <= "9" && Number(t) <= root.accountEntries.length)
        root.pointAt("account", Number(t) - 1)
    }

    Flickable {
      id: panelFlick
      readonly property real overhang: Style.space(8)
      anchors.fill: parent
      anchors.leftMargin: -overhang
      contentWidth: width
      contentHeight: column.implicitHeight
      clip: true
      boundsBehavior: Flickable.StopAtBounds
      flickableDirection: Flickable.VerticalFlick
      interactive: contentHeight > height
      ScrollBar.vertical: ScrollBar {
        id: panelScroll
        policy: ScrollBar.AsNeeded
      }

      Column {
        id: column
        x: LayoutMirroring.enabled ? (panelFlick.interactive ? panelScroll.width + Style.space(6) : 0) : panelFlick.overhang
        width: Math.max(0, panelFlick.width - panelFlick.overhang - (panelFlick.interactive ? panelScroll.width + Style.space(6) : 0))
        spacing: Style.space(16)

        PanelHero {
          id: hero
          width: parent.width
          title: Commons.I18n.t("agents.title")
          meta: root.heroPhrase
          foreground: root.foreground
          fontFamily: root.fontFamily

          iconComponent: Component {
            Text {
              textFormat: Text.PlainText
              text: root.barGlyph
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.display
            }
          }

          trailingControl: Component {
            Row {
              spacing: Style.space(6)
              visible: root.backendAvailable && (root.addStage === "" || root.addButtonShown)

              HeroButton {
                visible: root.addButtonShown
                hasCursor: root.hasKey("add")
                onHovered: root.pointAt("add")
                readonly property bool adding: root.addStage !== ""
                glyph: adding ? "󰅖" : "󰐕"
                tooltip: adding
                  ? Commons.I18n.t("agents.backToLimits")
                  : root.tr(["agents.addTitle", "agents.addSubscription"], "Add an agent")
                onClicked: adding ? root.cancelAdd() : root.addAccount()
              }

              HeroButton {
                visible: root.addStage === ""
                hasCursor: root.hasKey("launch")
                onHovered: root.pointAt("launch")
                glyph: "󰞷"
                tooltip: root.tr("agents.startDefaultAgent", "Start default agent")
                onClicked: root.launchAgent()
              }
            }
          }
        }

        Text {
          visible: !root.backendAvailable
          width: parent.width
          textFormat: Text.PlainText
          text: "Omarchy Agents tooling is unavailable on this system."
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          wrapMode: Text.WordWrap
        }

        AddView {
          visible: root.backendAvailable && (root.addStage !== "" || root.blankSlate)
          width: column.width
        }

        // Subtle column caption clearly identifying inline provider percentages as remaining allowance.
        Item {
          visible: root.backendAvailable && root.addStage === "" && root.providers.length > 0
          width: column.width
          implicitHeight: remainingHeader.implicitHeight

          Text {
            id: remainingHeader
            x: Math.round(parent.width * 0.34)
            width: Math.round(parent.width * 0.49)
            horizontalAlignment: Text.AlignHCenter
            textFormat: Text.PlainText
            text: "REMAINING"
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Math.max(9, Style.font.caption - 1)
            font.bold: true
            font.letterSpacing: 0.8
          }
        }

        Repeater {
          id: providerSections
          model: root.backendAvailable && root.addStage === "" ? root.providers : []

          ProviderSection {
            required property var modelData
            required property int index
            width: column.width
            provider: (index >= 0 && index < root.providers.length ? root.providers[index] : null) || modelData
            providerIndex: index
          }
        }

        PanelSeparator {
          visible: root.backendAvailable && root.addStage === "" && !root.blankSlate
          foreground: root.foreground
        }

        Column {
          visible: root.backendAvailable && root.addStage === "" && !root.blankSlate
          width: parent.width
          spacing: Style.space(12)

          PanelSectionHeader {
            text: Commons.I18n.t("agents.makeSomethingCool")
            foreground: root.foreground
            fontFamily: root.fontFamily
          }

          Row {
            id: tileRow
            width: parent.width
            spacing: Style.space(10)

            Repeater {
              model: root.starterPrompts

              StarterTile {
                required property var modelData
                required property int index
                hasCursor: root.hasKey("starter", index)
                onHovered: root.pointAt("starter", index)
                width: (tileRow.width - tileRow.spacing * 2) / 3
                glyph: modelData.glyph
                title: modelData.label
                onClicked: root.startPrompt(modelData)
              }
            }
          }
        }

        Text {
          textFormat: Text.PlainText
          visible: text !== ""
          width: parent.width
          topPadding: Style.space(2)
          text: root.footerText()
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          horizontalAlignment: Text.AlignHCenter
          elide: Text.ElideRight
        }
      }
    }
  }

  // ------------------------------------------------------------ components

  component AddView: Column {
    id: add
    spacing: Style.space(14)

    PanelSeparator { foreground: root.foreground }

    Text {
      visible: root.blankSlate && root.picking
      width: parent.width
      text: root.tr(["agents.signInIntro", "agents.firstBecomesDefault"], "Sign in to an agent subscription to track usage limits here.")
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Row {
      id: choiceRow
      visible: root.picking
      width: parent.width
      spacing: Style.space(10)

      Repeater {
        model: root.picking ? root.addProviders : []

        Item {
          id: choice
          required property var modelData
          required property int index
          readonly property string state: root.addChecks[modelData.providerId] || ""
          readonly property bool available: state === "first" || state === "additional"
          readonly property bool hasCursor: root.hasKey("choice", index)
          width: (choiceRow.width - choiceRow.spacing * (root.addProviders.length - 1)) / Math.max(1, root.addProviders.length)
          implicitHeight: choiceBody.implicitHeight + Style.space(16)
          onHasCursorChanged: if (hasCursor) root.revealItem(choice)

          Column {
            id: choiceBody
            anchors.centerIn: parent
            spacing: Style.space(10)

            ProviderIcon {
              anchors.horizontalCenter: parent.horizontalCenter
              provider: choice.modelData
              size: Style.font.display * 1.6
              scale: choice.hasCursor ? 1.08 : 1.0
              Behavior on scale { NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutQuad } }
            }

            Text {
              anchors.horizontalCenter: parent.horizontalCenter
              textFormat: Text.PlainText
              text: choice.modelData.providerName
              color: choice.hasCursor ? Commons.Color.accent : root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              font.bold: true
            }
          }

          MouseArea {
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: choice.available ? Qt.PointingHandCursor : Qt.ArrowCursor
            onEntered: root.pointAt("choice", choice.index)
            onClicked: root.chooseAddProvider(choice.modelData.providerId)
          }
        }
      }
    }

    Column {
      visible: root.addStage === "name"
      width: parent.width
      spacing: Style.space(10)

      Text {
        width: parent.width
        text: Commons.I18n.t("agents.nameAccount")
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
      }

      TextField {
        id: addNameField
        width: parent.width
        placeholderText: Commons.I18n.t("agents.placeholderWork")
        foreground: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        onVisibleChanged: if (visible) { text = ""; forceActiveFocus() }
        onAccepted: root.startAdd(text.trim())
        Keys.onEscapePressed: function(event) { root.cancelAdd(); event.accepted = true }
      }
    }

    Column {
      visible: root.addStage === "running"
      width: parent.width
      spacing: Style.space(12)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: root.addStatus
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }

      Column {
        visible: root.addCode !== ""
        width: parent.width
        spacing: Style.space(4)

        Text {
          text: Commons.I18n.t("agents.confirmCode")
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }

        Text {
          textFormat: Text.PlainText
          text: root.addCode
          color: Commons.Color.accent
          font.family: root.fontFamily
          font.pixelSize: Style.font.display
          font.bold: true
          font.letterSpacing: 2
        }
      }

      Column {
        visible: root.addNeedsPaste
        width: parent.width
        spacing: Style.space(6)

        Text {
          width: parent.width
          text: Commons.I18n.t("agents.pasteCode")
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          wrapMode: Text.WordWrap
        }

        TextField {
          id: pasteField
          width: parent.width
          maximumLength: Model.MAX_AUTH_PASTE_CHARS
          placeholderText: Commons.I18n.t("agents.placeholderCode")
          foreground: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
          onAccepted: { root.submitPaste(text); text = "" }
          Keys.onEscapePressed: function(event) { root.cancelAdd(); event.accepted = true }
        }
      }

      TextLink {
        visible: root.addUrl !== ""
        text: Commons.I18n.t("agents.reopenSignIn")
        onClicked: root.reopenSignIn()
      }
    }

    Text {
      visible: root.addStage === "done" || root.addStage === "error"
      width: parent.width
      textFormat: Text.PlainText
      text: root.addResult
      color: root.addStage === "error" ? root.urgent : root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
    }
  }

  component ProviderSection: Column {
    id: section
    property var provider: null
    property int providerIndex: -1
    property bool editingThreshold: false
    property string thresholdOverride: ""
    readonly property var accounts: root.providerAccounts(provider)
    readonly property bool multi: accounts.length > 1
    readonly property var quotaItems: root.inlineQuotaItems(provider)
    readonly property var balance: provider ? (provider.balance || null) : null
    readonly property int displayThreshold: {
      var parsed = Model.safeSwitchThreshold(thresholdOverride)
      return parsed >= 50 ? parsed : root.switchThreshold(provider)
    }
    readonly property real leftColWidth: Math.round(width * 0.34)
    readonly property real quotaColX: leftColWidth
    readonly property real quotaColWidth: Math.round(width * 0.49)
    readonly property real tierColWidth: Math.max(0, width - leftColWidth - quotaColWidth)
    spacing: Style.space(10)
    opacity: root.dragProviderId !== "" && provider && root.dragProviderId === provider.providerId ? 0.5 : 1.0

    onProviderChanged: thresholdOverride = ""
    onEditingThresholdChanged: root.editingCount = Math.max(0, root.editingCount + (editingThreshold ? 1 : -1))
    Component.onDestruction: if (editingThreshold) root.editingCount = Math.max(0, root.editingCount - 1)

    Connections {
      target: root.backend
      function onActionErrorSerialChanged() { section.thresholdOverride = "" }
    }

    function startThresholdEdit() {
      if (!section.multi || root.accountModeAvailable || !root.accountThresholdAvailable) return
      editingThreshold = true
      thresholdField.text = String(displayThreshold)
      thresholdField.forceActiveFocus()
      thresholdField.selectAll()
    }

    function finishThresholdEdit(save) {
      if (!editingThreshold) return
      var raw = thresholdField.text.trim()
      editingThreshold = false
      root.focusKeys()
      if (!save) return
      var parsed = Model.safeSwitchThreshold(raw)
      if (parsed < 50) {
        if (root.backend) {
          root.backend.actionError = "Threshold must be between 50% and 100%"
          root.backend.actionErrorSerial++
        }
        return
      }
      if (parsed !== root.switchThreshold(provider)) {
        thresholdOverride = String(parsed)
        root.setSwitchThreshold(provider, parsed)
      }
    }

    PanelSeparator { foreground: root.foreground }

    Item {
      id: sectionHead
      width: parent.width
      implicitHeight: Math.max(sectionMark.height, sectionName.implicitHeight, inlineQuotaHost.implicitHeight, sectionTier.implicitHeight, thresholdAction.visible ? thresholdAction.implicitHeight : 0)
      readonly property bool lit: root.dragProviderId !== "" ? root.dragTarget === section.providerIndex : root.hasKey("provider", section.providerIndex)
      onLitChanged: if (lit && root.dragProviderId === "") root.revealItem(sectionHead)

      CursorSurface {
        anchors.fill: sectionMark
        anchors.margins: -Style.space(5)
        z: -1
        hasCursor: sectionHead.lit
        foreground: root.foreground
      }

      ProviderIcon {
        id: sectionMark
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        provider: section.provider

        MouseArea {
          anchors.fill: parent
          anchors.margins: -Style.space(4)
          hoverEnabled: true
          preventStealing: true
          cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
          onPressed: {
            root.dragProviderId = section.provider ? section.provider.providerId : ""
            root.dragTarget = section.providerIndex
          }
          onPositionChanged: function(mouse) {
            if (pressed) root.dragProviderOver(mapToItem(column, mouse.x, mouse.y).y)
          }
          onReleased: root.dropProvider()
          onCanceled: { root.dragProviderId = ""; root.dragTarget = -1 }
        }
      }

      Text {
        id: sectionName
        anchors.left: sectionMark.right
        anchors.leftMargin: Style.space(8)
        anchors.verticalCenter: parent.verticalCenter
        width: Math.max(0, Math.min(implicitWidth, section.leftColWidth - sectionMark.width - Style.space(8) - (sectionUsageNote.visible ? sectionUsageNote.implicitWidth + Style.space(6) : Style.space(4))))
        elide: Text.ElideRight
        textFormat: Text.PlainText
        text: section.provider ? section.provider.providerName : ""
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        font.bold: true
      }

      UsageNote {
        id: sectionUsageNote
        anchors.left: sectionName.right
        anchors.leftMargin: Style.space(5)
        anchors.verticalCenter: sectionName.verticalCenter
        visible: !section.multi && message !== ""
        record: section.provider
      }

      Item {
        id: inlineQuotaHost
        visible: !section.multi
        x: section.quotaColX
        width: section.quotaColWidth
        anchors.verticalCenter: parent.verticalCenter
        implicitHeight: Math.max(singleQuotaSummary.implicitHeight, inlineBalanceText.implicitHeight, quotaUnavailableText.implicitHeight)

        InlineQuotaSummary {
          id: singleQuotaSummary
          visible: section.quotaItems.length > 0
          anchors.centerIn: parent
          maxWidth: parent.width
          items: section.quotaItems
          stale: !!section.provider && section.provider.limitsStale === true
          fetchedAt: section.provider ? Number(section.provider.limitsFetchedAt || 0) : 0
          credits: section.provider ? section.provider.resetCredits : null
        }

        Text {
          id: inlineBalanceText
          visible: section.quotaItems.length === 0 && !!section.balance
          anchors.centerIn: parent
          width: Math.min(implicitWidth, parent.width)
          horizontalAlignment: Text.AlignHCenter
          elide: Text.ElideRight
          textFormat: Text.PlainText
          text: section.balance ? root.formatMoney(section.balance.remaining, section.balance.currency) + " left" : ""
          color: root.balanceAlarming(section.balance) ? root.urgent : Qt.alpha(root.foreground, 0.78)
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          font.bold: root.balanceAlarming(section.balance)
          font.features: { "tnum": 1 }

          HoverHandler { id: balHover }
          PanelToolTip {
            visible: balHover.hovered && inlineBalanceText.visible && root.balanceDetailText(section.balance) !== ""
            text: root.balanceDetailText(section.balance)
          }
        }

        Text {
          id: quotaUnavailableText
          visible: section.quotaItems.length === 0 && !section.balance
          anchors.centerIn: parent
          width: Math.min(implicitWidth, parent.width)
          horizontalAlignment: Text.AlignHCenter
          elide: Text.ElideRight
          textFormat: Text.PlainText
          text: "Quota unavailable"
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption

          HoverHandler { id: unavailHover }
          PanelToolTip {
            visible: unavailHover.hovered && quotaUnavailableText.visible && root.usageNote(section.provider) !== ""
            text: root.usageNote(section.provider)
          }
        }
      }

      Text {
        id: sectionTier
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: section.tierColWidth
        horizontalAlignment: Text.AlignRight
        elide: Text.ElideRight
        visible: !section.multi
        textFormat: Text.PlainText
        text: root.planLabel(section.provider)
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Item {
        id: thresholdAction
        visible: section.multi && !root.accountModeAvailable && root.accountThresholdAvailable
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        implicitWidth: section.editingThreshold ? thresholdField.width : thresholdLink.implicitWidth
        implicitHeight: section.editingThreshold ? thresholdField.implicitHeight : thresholdLink.implicitHeight

        TextLink {
          id: thresholdLink
          visible: !section.editingThreshold
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          picked: root.hasKey("threshold", section.providerIndex)
          text: "Notify at " + Commons.I18n.formatNumber(section.displayThreshold) + "%"
            + (picked ? " ⏎" : "")
          tooltip: "Offer to switch accounts at " + Commons.I18n.formatNumber(section.displayThreshold) + "% (50–100%). Click to edit."
          onClicked: section.startThresholdEdit()
        }

        TextField {
          id: thresholdField
          visible: section.editingThreshold
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          width: Style.space(56)
          foreground: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          horizontalPadding: Style.space(4)
          verticalPadding: Style.space(1)
          inputMethodHints: Qt.ImhDigitsOnly
          onAccepted: section.finishThresholdEdit(true)
          onActiveFocusChanged: if (!activeFocus) section.finishThresholdEdit(false)
          Keys.onEscapePressed: function(event) {
            section.finishThresholdEdit(false)
            event.accepted = true
          }
        }
      }
    }

    TextLink {
      visible: !section.multi && root.needsSignIn(section.provider)
      picked: root.hasKey("providerSignin", section.providerIndex)
      text: Commons.I18n.t("agents.signInRequired")
      idleColor: root.urgent
      tooltip: Commons.I18n.t("agents.signInAgainProvider").arg(section.provider ? section.provider.providerName : "")
      onClicked: root.signInAgain(section.provider, null)
    }

    Text {
      visible: !section.multi && text !== ""
      width: parent.width
      textFormat: Text.PlainText
      text: root.resetCreditsText(section.provider ? section.provider.resetCredits : null)
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
    }

    // Balance detail line when a provider carries both rate limits and prepaid balance.
    Text {
      visible: !section.multi && section.quotaItems.length > 0 && !!section.balance
      width: parent.width
      textFormat: Text.PlainText
      text: section.balance
        ? Commons.I18n.t("agents.balance") + ": " + root.formatMoney(section.balance.remaining, section.balance.currency) + " left"
          + (root.balanceDetailText(section.balance) !== "" ? " · " + root.balanceDetailText(section.balance) : "")
        : ""
      color: root.balanceAlarming(section.balance) ? root.urgent : root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }

    Repeater {
      model: section.multi ? section.accounts : []

      Column {
        id: accountBlock
        required property var modelData
        required property int index
        readonly property var accountQuotaItems: root.inlineQuotaItems({ limits: accountBlock.modelData.limits || [] })
        width: section.width
        topPadding: index > 0 ? Style.space(4) : 0
        spacing: Style.space(6)

        AccountHeader {
          width: parent.width
          account: accountBlock.modelData
          owner: section.provider
          picked: root.isPicked(section.provider, accountBlock.modelData)
        }

        InlineQuotaSummary {
          visible: accountBlock.accountQuotaItems.length > 0
          maxWidth: accountBlock.width
          items: accountBlock.accountQuotaItems
          stale: accountBlock.modelData.stale === true
          fetchedAt: Number(accountBlock.modelData.fetchedAt || 0)
          credits: accountBlock.modelData.resetCredits || null
        }
      }
    }
  }

  component ProviderIcon: Item {
    id: mark
    property var provider: null
    property var candidates: root.iconCandidatesForProvider(provider, root.surface)
    property string candidatesKey: candidates.join("\n")
    property int candidateIndex: 0
    onCandidatesKeyChanged: candidateIndex = 0
    property real size: Style.font.heading

    width: size
    height: size

    Image {
      id: markImage
      anchors.fill: parent
      source: mark.candidateIndex < mark.candidates.length ? mark.candidates[mark.candidateIndex] : ""
      sourceSize.width: mark.size * 2
      sourceSize.height: mark.size * 2
      fillMode: Image.PreserveAspectFit
      onStatusChanged: if (status === Image.Error && mark.candidateIndex < mark.candidates.length)
        Qt.callLater(function() { mark.candidateIndex++ })
    }

    Text {
      anchors.centerIn: parent
      visible: markImage.status !== Image.Ready
      textFormat: Text.PlainText
      text: root.barGlyph
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: mark.size
    }
  }

  component StarterTile: Rectangle {
    id: tile
    signal clicked()
    signal hovered()
    property string glyph: ""
    property string title: ""
    property bool hasCursor: false
    implicitHeight: tileBody.implicitHeight + Style.space(20)
    radius: Style.cornerRadius
    color: hasCursor ? root.alpha(Commons.Color.accent, 0.14) : root.alpha(root.foreground, 0.05)
    onHasCursorChanged: if (hasCursor) root.revealItem(tile)

    Row {
      id: tileBody
      anchors.centerIn: parent
      spacing: Style.space(8)

      Text {
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: tile.glyph
        color: Commons.Color.accent
        font.family: root.fontFamily
        font.pixelSize: Style.font.heading
      }

      Text {
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: tile.title
        color: tile.hasCursor ? Commons.Color.accent : root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        font.bold: true
      }
    }

    MouseArea {
      id: tileMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: tile.hovered()
      onClicked: tile.clicked()
    }

    PanelToolTip {
      visible: tileMouse.containsMouse
      text: Commons.I18n.t("agents.startOnNew").arg(tile.title.toLowerCase())
    }
  }

  component HeroButton: Rectangle {
    id: heroButton
    signal clicked()
    signal hovered()
    property string glyph: ""
    property string tooltip: ""
    property bool hasCursor: false
    implicitWidth: Style.space(34)
    implicitHeight: implicitWidth
    radius: Style.cornerRadius
    color: root.alpha(Commons.Color.accent, hasCursor ? 0.3 : 0.12)
    border.width: hasCursor ? Math.max(1, Style.hoverBorderWidth) : 0
    border.color: Commons.Color.accent
    onHasCursorChanged: if (hasCursor) root.revealItem(heroButton)

    Text {
      anchors.centerIn: parent
      textFormat: Text.PlainText
      text: heroButton.glyph
      color: Commons.Color.accent
      font.family: root.fontFamily
      font.pixelSize: Style.font.heading
    }

    MouseArea {
      id: heroMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: heroButton.hovered()
      onClicked: heroButton.clicked()
    }

    PanelToolTip {
      visible: heroMouse.containsMouse
      text: heroButton.tooltip
    }
  }

  component TextLink: Text {
    id: link
    signal clicked()
    property bool current: false
    property bool picked: false
    property string tooltip: ""
    property color idleColor: root.dim
    readonly property bool hot: linkMouse.containsMouse || picked
    onPickedChanged: if (picked) root.revealItem(link)
    textFormat: Text.PlainText
    color: current ? Commons.Color.accent : (hot ? root.foreground : idleColor)
    font.family: root.fontFamily
    font.pixelSize: Style.font.caption
    font.bold: current
    font.underline: hot && !current

    MouseArea {
      id: linkMouse
      anchors.fill: parent
      anchors.margins: -Style.space(4)
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: link.clicked()
    }

    PanelToolTip {
      visible: link.tooltip !== "" && linkMouse.containsMouse
      text: link.tooltip
    }
  }

  component AccountHeader: Item {
    id: head
    property var account: ({})
    property var owner: null
    property bool picked: false
    property bool editing: false
    property string renamedTo: ""
    readonly property bool isActive: account.active === true
    readonly property bool autoOn: root.autoSwitchFor(owner)
    readonly property string pickedKind: picked && root.keyTarget ? root.keyTarget.kind : ""
    readonly property string label: renamedTo !== "" ? renamedTo : String(account.label || account.id || "")

    onAccountChanged: renamedTo = ""
    onEditingChanged: root.editingCount = Math.max(0, root.editingCount + (editing ? 1 : -1))
    Component.onDestruction: if (editing) root.editingCount = Math.max(0, root.editingCount - 1)
    onPickedChanged: if (picked) root.revealItem(head)

    Connections {
      target: root.backend
      function onActionErrorSerialChanged() { head.renamedTo = "" }
    }

    HoverHandler { id: useHover }
    implicitHeight: Math.max(headText.implicitHeight, headAction.implicitHeight)

    function startRename() {
      if (!root.accountRenameAvailable) return
      editing = true
      nameField.text = label
      nameField.forceActiveFocus()
      nameField.selectAll()
    }

    function finishRename(save) {
      if (!editing) return
      var value = nameField.text.trim()
      editing = false
      root.focusKeys()
      if (save && value !== "" && value !== label) {
        renamedTo = value
        root.renameAccount(owner, account, value)
      }
    }

    Item {
      id: headText
      anchors.left: parent.left
      anchors.right: headAction.left
      anchors.rightMargin: Style.spacing.sm
      implicitHeight: head.editing ? nameField.implicitHeight : nameText.implicitHeight

      Text {
        id: nameText
        textFormat: Text.PlainText
        visible: !head.editing
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        width: Math.min(implicitWidth, parent.width * 0.6)
        text: head.label
        color: head.picked ? Commons.Color.accent : root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        font.bold: head.isActive
        font.underline: root.accountRenameAvailable && nameMouse.containsMouse
        elide: Text.ElideRight

        MouseArea {
          id: nameMouse
          anchors.fill: parent
          hoverEnabled: true
          cursorShape: root.accountRenameAvailable ? Qt.IBeamCursor : Qt.ArrowCursor
          onClicked: head.startRename()
        }

        PanelToolTip {
          visible: nameMouse.containsMouse && String(head.account.email || "") !== ""
          text: String(head.account.email || "")
        }
      }

      Row {
        id: detailRow
        visible: !head.editing
        anchors.left: nameText.right
        anchors.leftMargin: Style.space(8)
        anchors.verticalCenter: nameText.verticalCenter
        width: Math.max(0, parent.width - nameText.width - Style.space(8))
        spacing: Style.space(8)

        Text {
          textFormat: Text.PlainText
          visible: text !== ""
          width: Math.max(0, Math.min(implicitWidth, detailRow.width
            - (accountNote.visible ? accountNote.implicitWidth + detailRow.spacing : 0)
            - (signInDot.visible ? signInDot.implicitWidth + detailRow.spacing : 0)
            - (signInLink.visible ? signInLink.implicitWidth + detailRow.spacing : 0)))
          elide: Text.ElideRight
          text: {
            var detail = root.accountDetail(head.account)
            return detail !== "" ? "· " + detail : ""
          }
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }

        UsageNote {
          id: accountNote
          record: head.account
        }

        Text {
          id: signInDot
          visible: root.needsSignIn(head.account)
          text: "·"
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }

        TextLink {
          id: signInLink
          visible: root.needsSignIn(head.account)
          picked: head.pickedKind === "signin"
          text: Commons.I18n.t("agents.signInRequired")
          idleColor: root.urgent
          tooltip: Commons.I18n.t("agents.signInAgainAccount")
          onClicked: root.signInAgain(head.owner, head.account)
        }
      }

      TextField {
        id: nameField
        visible: head.editing
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        foreground: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        horizontalPadding: Style.space(4)
        verticalPadding: Style.space(1)
        onAccepted: head.finishRename(true)
        onActiveFocusChanged: if (!activeFocus) head.finishRename(false)
        Keys.onEscapePressed: function(event) {
          head.finishRename(false)
          event.accepted = true
        }
      }
    }

    Item {
      id: headAction
      anchors.right: parent.right
      anchors.top: parent.top
      implicitWidth: head.isActive ? headActive.implicitWidth : useRow.implicitWidth
      implicitHeight: head.isActive ? headActive.implicitHeight : useRow.implicitHeight

      Text {
        id: headActive
        visible: head.isActive
        anchors.right: parent.right
        text: root.tr("agents.active", "Active")
        textFormat: Text.PlainText
        color: Commons.Color.accent
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
      }

      Row {
        id: useRow
        visible: !head.isActive
        anchors.right: parent.right
        spacing: Style.space(12)

        TextLink {
          visible: root.accountModeAvailable && (head.autoOn || useHover.hovered || head.picked)
          text: root.tr("agents.autoswitch", "Autoswitch") + (head.pickedKind === "autoswitch" ? " ⏎" : "")
          picked: head.pickedKind === "autoswitch"
          current: head.autoOn
          tooltip: head.autoOn
            ? root.tr("agents.stopAutoSwitch", "Stop switching accounts automatically")
            : root.tr("agents.switchAutoAt", "Switch accounts automatically at %1%").arg(Commons.I18n.formatNumber(root.switchThreshold(head.owner)))
          onClicked: root.setSwitchMode(head.owner, head.autoOn ? "manual" : "auto")
        }

        TextLink {
          visible: root.accountUseAvailable && (!head.autoOn || useHover.hovered || head.picked)
          text: root.tr("agents.use", "Use") + (head.pickedKind === "account" ? " ⏎" : "")
          picked: head.pickedKind === "account"
          tooltip: "Switch new sessions to this account"
          onClicked: root.useAccount(head.owner, head.account)
        }
      }
    }
  }

  component UsageNote: Text {
    id: noteMark
    property var record: null
    readonly property string message: root.usageNote(record)
    visible: message !== ""
    text: "󰋽"
    textFormat: Text.PlainText
    color: root.dim
    font.family: root.fontFamily
    font.pixelSize: Style.font.caption

    HoverHandler { id: noteHover }

    PanelToolTip {
      visible: noteHover.hovered && noteMark.visible
      implicitWidth: Math.min(implicitContentWidth + leftPadding + rightPadding, Style.space(320))
      text: noteMark.message
    }
  }

  // Inline remaining-allowance readout ("45% 5hr / 78% Weekly") with independent
  // per-window warning colors and reset/detail hover tooltip.
  component InlineQuotaSummary: Item {
    id: summary
    property var items: []
    property bool stale: false
    property real fetchedAt: 0
    property var credits: null
    property real maxWidth: 220

    implicitWidth: Math.min(quotaRow.implicitWidth, maxWidth)
    implicitHeight: quotaRow.implicitHeight
    width: implicitWidth
    height: implicitHeight
    clip: true

    HoverHandler { id: quotaHover }

    PanelToolTip {
      visible: quotaHover.hovered && summary.items.length > 0
      text: root.quotaTooltipText(summary.items, summary.stale, summary.fetchedAt, summary.credits)
    }

    Row {
      id: quotaRow
      spacing: 0

      Repeater {
        model: summary.items

        Row {
          required property var modelData
          required property int index
          spacing: 0

          Text {
            visible: index > 0
            textFormat: Text.PlainText
            text: " / "
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }

          Text {
            textFormat: Text.PlainText
            text: Commons.I18n.formatNumber(modelData.remainingPercent) + "% " + modelData.shortLabel
            color: modelData.alarming ? root.urgent : Qt.alpha(root.foreground, 0.78)
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: modelData.alarming
            font.features: { "tnum": 1 }
          }
        }
      }
    }
  }
}
