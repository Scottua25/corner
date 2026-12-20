import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons as Commons
import "Model.js" as Model

// Single-instance, visibility-aware Agents data and onboarding backend.
// All external file and subprocess reads pass through agents/bounded_io.py so
// per-file, aggregate byte, directory-scan, file-count, serialized stdout, and
// line limits are enforced before bytes enter Quickshell's shared memory.
Item {
  id: root
  property bool destroying: false
  visible: false

  // Enabled when Agents is shown in Corner Controls or the Agents panel is open.
  property bool enabled: false
  property bool panelVisible: false
  property string pillProvider: "auto"
  property string pillWindow: "auto"
  property var barConfig: ({})
  property var barWidgetRegistry: null
  property string omarchyPath: ""

  readonly property string home: Quickshell.env("HOME") || ""
  readonly property string stateHome: Quickshell.env("XDG_STATE_HOME") || (home + "/.local/state")
  readonly property string usageDir: stateHome + "/omarchy/agents/usage"
  readonly property string orderPath: stateHome + "/omarchy/agents/order.json"
  readonly property string helperPath: decodeURIComponent(String(Qt.resolvedUrl("bounded_io.py")).replace(/^file:\/\//, ""))

  readonly property var registryMeta: {
    var rev = barWidgetRegistry ? barWidgetRegistry.revision : 0
    return barWidgetRegistry && typeof barWidgetRegistry.metadataFor === "function"
      ? barWidgetRegistry.metadataFor("omarchy.agents")
      : null
  }
  readonly property string pluginDir: {
    if (registryMeta && typeof registryMeta.sourceDir === "string" && registryMeta.sourceDir !== "")
      return registryMeta.sourceDir
    var base = omarchyPath || Quickshell.env("OMARCHY_PATH") || ""
    return base !== "" ? base + "/shell/plugins/agents" : ""
  }
  readonly property var settings: Model.extractBarConfigSettings(barConfig, registryMeta ? registryMeta.defaults : ({}))

  // Tool availability (probed on demand only once enabled).
  property bool cliChecked: false
  property bool cliAvailable: false
  property bool accountAddAvailable: false
  property bool accountUseAvailable: false
  property bool accountRenameAvailable: false
  property bool accountModeAvailable: false
  property bool accountThresholdAvailable: false
  property bool agentMakeAvailable: false
  property bool agentPromptAvailable: false
  readonly property bool available: !cliChecked || cliAvailable
  readonly property bool active: enabled && cliChecked && cliAvailable

  // Parsed usage state from bounded_io.py read-state (last-known-good preserved on errors).
  property var recordsById: ({})
  property var providerOrder: []
  property string detectedHostname: ""
  property int dataRevision: 0
  property int skippedRecordCount: 0
  property bool stateTruncated: false

  // Account action failure feedback.
  property string actionError: ""
  property int actionErrorSerial: 0

  // Clock tick for countdowns and alarming evaluation.
  property double nowMs: Date.now()

  // Sync state.
  readonly property bool syncEnabled: Model.parseSyncEnabled(setting("syncMode", setting("syncEnabled", false)))
  readonly property string syncDir: String(setting("syncDir", ""))
  readonly property string syncFileName: String(setting("syncFileName", ""))
  readonly property string syncDeviceId: String(setting("syncDeviceId", ""))
  readonly property string syncEffectiveDir: Model.expandPath(syncDir, home)
  readonly property string syncEffectiveFileName: Model.safeSnapshotFileName(syncFileName, syncDeviceId, hostFallback())
  readonly property string syncEffectiveDeviceId: Model.safeDeviceId(syncDeviceId || syncEffectiveFileName.replace(/\.json$/i, ""), hostFallback())
  property var aggregateData: ({})
  property int syncRevision: 0
  property bool syncRunning: false
  property bool syncRequestedWhileRunning: false
  property string syncStatusText: ""
  property int syncSkippedCount: 0
  property bool syncTruncated: false

  // Derived provider models for Panel and ControlCenter.
  readonly property var enabledProviders: {
    var rev = dataRevision
    var srev = syncRevision
    return Model.buildEnabledProviders(recordsById, aggregateData, syncConfigured(), settings, providerOrder)
  }
  readonly property var subscribedProviders: enabledProviders.filter(Model.providerHasSubscription)
  readonly property bool alarming: {
    var rev = dataRevision
    var t = nowMs
    return Model.anyAlarming(subscribedProviders, t)
  }
  readonly property var pillDisplay: {
    var rev = dataRevision
    var t = nowMs
    return Model.pillDisplay(subscribedProviders, enabledProviders, t, pillProvider, pillWindow)
  }
  readonly property string pillSubtitle: pillDisplay.text
  readonly property string pillProviderText: pillDisplay.provider
  readonly property string pillUsageText: pillDisplay.usage
  readonly property bool nearLimit: {
    var rev = dataRevision
    return Model.isNearLimit(recordsById, settings)
  }
  readonly property int refreshIntervalSec: Math.max(30, Math.min(3600, Math.round(Model.finiteNumber(setting("refreshIntervalSec", 900), 900))))

  // Onboarding / reauth state (persists across Corner focus loss until complete or cancelled).
  readonly property var addProviders: [
    { providerId: "claude", providerName: "Claude Code" },
    { providerId: "codex", providerName: "Codex" },
    { providerId: "grok", providerName: "Grok" }
  ]
  property string addStage: ""
  property string addProvider: ""
  property var addChecks: ({})
  property string addStatus: ""
  property string addCode: ""
  property string addUrl: ""
  property bool addNeedsPaste: false
  property string addResult: ""
  property bool addPrivate: false
  property int addRunId: 0
  property var pendingAddSpec: null
  readonly property bool addRunning: addStage === "running" || (addProcess.running && addProcess.runId === addRunId)

  property string pendingUpdateKind: ""
  property var retryAgentIds: []
  property bool refreshing: updateProcess.running && updateProcess.runId === updateRunId

  function isNormalExit(code, status) {
    return code === 0 && (status === undefined || status === null || status === 0 || status === Process.NormalExit)
  }

  function setting(name, fallback) {
    var value = settings ? settings[name] : undefined
    return value === undefined || value === null ? fallback : value
  }

  function hostFallback() {
    return Quickshell.env("HOSTNAME") || detectedHostname || Quickshell.env("HOST") || Quickshell.env("USER") || "device"
  }

  function syncConfigured() {
    return syncEnabled === true && String(syncDir || "").trim() !== ""
  }

  function addProviderName(id) {
    for (var i = 0; i < addProviders.length; i++)
      if (addProviders[i].providerId === id) return addProviders[i].providerName
    return id
  }

  property int processKillDelayMs: 2500

  function managedProcesses() {
    return [probeProcess, readStateProcess, updateProcess, syncProcess, actionProcess, checkProcess, orderWriteProcess]
  }

  function scheduleKillEscalation() {
    var list = managedProcesses()
    var now = Date.now()
    var nextDelay = -1
    for (var i = 0; i < list.length; i++) {
      var p = list[i]
      if (!p || !p.running || !p.termSent || p.killSent) continue
      var rem = p.killDeadlineMs - now
      if (rem <= 0) {
        p.killSent = true
        p.signal(9)
      } else if (nextDelay < 0 || rem < nextDelay) {
        nextDelay = rem
      }
    }
    if (nextDelay > 0) {
      processKillTimer.interval = Math.max(25, Math.ceil(nextDelay))
      processKillTimer.restart()
    } else {
      processKillTimer.stop()
    }
  }

  function terminateProcess(proc, delayMs) {
    if (!proc || !proc.running) return
    if (!proc.termSent) {
      proc.termSent = true
      proc.killSent = false
      proc.killDeadlineMs = Date.now() + Math.max(100, delayMs === undefined ? processKillDelayMs : delayMs)
      proc.signal(15)
      scheduleKillEscalation()
    }
  }

  function resetProcessTermState(proc) {
    if (!proc) return
    proc.termSent = false
    proc.killSent = false
    proc.killDeadlineMs = 0
  }

  Timer {
    id: processKillTimer
    interval: 2000
    repeat: false
    onTriggered: root.scheduleKillEscalation()
  }

  // ------------------------------------------------------------- lifecycle

  property bool backendDeactivating: false
  property bool backendDeactivated: true

  onEnabledChanged: {
    if (enabled) {
      backendDeactivated = false
      nowMs = Date.now()
      probeTools()
    } else {
      cliChecked = false
      deactivateBackend()
    }
  }

  onActiveChanged: {
    if (active) {
      backendDeactivated = false
      activateBackend()
    } else {
      deactivateBackend()
    }
  }

  Component.onCompleted: {
    if (enabled) {
      backendDeactivated = false
      nowMs = Date.now()
      probeTools()
    }
  }

  onPanelVisibleChanged: {
    if (panelVisible && active) {
      nowMs = Date.now()
      actionError = ""
      readState()
      refreshLimits()
    }
  }

  onSyncEnabledChanged: handleSyncSettingsChanged()
  onSyncDirChanged: handleSyncSettingsChanged()
  onSyncFileNameChanged: if (active && syncConfigured()) scheduleSync()
  onSyncDeviceIdChanged: if (active && syncConfigured()) scheduleSync()

  function activateBackend() {
    readState()
    runUpdate(nearLimit ? "limits" : "normal")
    if (syncConfigured()) scheduleSync()
  }

  function deactivateBackend() {
    if (backendDeactivated || backendDeactivating) return
    backendDeactivating = true
    backendDeactivated = true
    try {
      limitsRetry.stop()
      syncDebounce.stop()
      probePending = false
      statePending = false
      syncRequestedWhileRunning = false
      syncRunning = false
      checkPending = false
      pendingUpdateKind = ""
      retryAgentIds = []
      actionQueue = []
      activeActionMeta = null
      actionError = ""

      // Invalidate all non-interactive runs and stop their helper process groups.
      // Intentional user-initiated auth (addProcess) is preserved across hide/focus loss.
      probeRunId++; probeSettled = true
      syncRunId++; syncSettled = true
      checkRunId++; checkSettled = true
      actionRunId++; actionSettled = true
      terminateProcess(probeProcess)
      terminateProcess(syncProcess)
      terminateProcess(checkProcess)
      terminateProcess(actionProcess)

      if (!addRunning) {
        stateRunId++; stateSettled = true
        updateRunId++; updateSettled = true
        terminateProcess(readStateProcess)
        terminateProcess(updateProcess)
      }
    } finally {
      backendDeactivating = false
    }
  }

  Component.onDestruction: {
    destroying = true
    deactivateBackend()
    addRunId++
    pendingAddSpec = null
    addDoneTimer.stop()
    terminateProcess(readStateProcess)
    terminateProcess(updateProcess)
    terminateProcess(orderWriteProcess)
    if (addProcess.running && !addProcess.termSent) {
      addProcess.termSent = true
      addProcess.signal(15)
    }
    processKillTimer.stop()
    addKillTimer.stop()
  }

  // ----------------------------------------------------------------- probe

  property int probeRunId: 0
  property bool probeStarted: false
  property bool probeStdoutDone: false
  property bool probeExited: false
  property bool probeSettled: true
  property int probeExitCode: -1
  property int probeExitStatus: -1
  property string probeStdout: ""
  property bool probePending: false

  function drainProbePending() {
    if (probePending && enabled && !destroying) {
      probePending = false
      Qt.callLater(function() { if (root && !root.destroying) root.probeTools() })
    }
  }

  function probeTools() {
    if (!enabled) return
    if (probeProcess.running || !probeSettled) {
      probePending = true
      return
    }
    probePending = false
    probeRunId++
    probeStarted = false
    probeStdoutDone = false
    probeExited = false
    probeSettled = false
    probeExitCode = -1
    probeExitStatus = -1
    probeStdout = ""
    resetProcessTermState(probeProcess)
    probeProcess.runId = probeRunId
    probeProcess.command = ["python3", helperPath, "probe"]
    probeProcess.running = true
  }

  function finalizeProbe(runId) {
    if (probeSettled || runId !== probeRunId || !probeStdoutDone || !probeExited) return
    probeSettled = true
    var avail = false
    var addAvail = false
    var useAvail = false
    var renameAvail = false
    var modeAvail = false
    var thresholdAvail = false
    var makeAvail = false
    var promptAvail = false
    if (isNormalExit(probeExitCode, probeExitStatus) && probeStdout.trim() !== "" && probeStdout.length <= 4096) {
      try {
        var parsed = JSON.parse(probeStdout)
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          avail = parsed.available === true
          addAvail = parsed.accountAddAvailable === true
          useAvail = parsed.accountUseAvailable === true
          renameAvail = parsed.accountRenameAvailable === true
          modeAvail = parsed.accountModeAvailable === true
          thresholdAvail = parsed.accountThresholdAvailable === true
          makeAvail = parsed.agentMakeAvailable === true
          promptAvail = parsed.agentPromptAvailable === true
        }
      } catch (e) {
        avail = false
        addAvail = false
        useAvail = false
        renameAvail = false
        modeAvail = false
        thresholdAvail = false
        makeAvail = false
        promptAvail = false
      }
    }
    cliAvailable = avail
    accountAddAvailable = addAvail
    accountUseAvailable = useAvail
    accountRenameAvailable = renameAvail
    accountModeAvailable = modeAvail
    accountThresholdAvailable = thresholdAvail
    agentMakeAvailable = makeAvail
    agentPromptAvailable = promptAvail
    cliChecked = true
    drainProbePending()
  }

  Process {
    id: probeProcess
    running: false
    property int runId: 0
    property bool termSent: false
    property bool killSent: false
    property double killDeadlineMs: 0
    onStarted: if (!root.probeSettled && runId === root.probeRunId) root.probeStarted = true
    onRunningChanged: {
      if (!running) {
        root.resetProcessTermState(probeProcess)
        root.scheduleKillEscalation()
        if (!root.probeSettled && runId === root.probeRunId && !root.probeStarted) {
          var failedRun = runId
          Qt.callLater(function() {
            if (!root || root.destroying || root.probeSettled || root.probeRunId !== failedRun || probeProcess.running || root.probeStarted) return
            root.probeExitCode = -1
            root.probeExitStatus = -1
            root.probeExited = true
            root.probeStdoutDone = true
            root.finalizeProbe(failedRun)
          })
        } else {
          root.drainProbePending()
        }
      }
    }
    onExited: function(code, status) {
      if (runId === root.probeRunId) {
        root.probeExitCode = code
        root.probeExitStatus = status
        root.probeExited = true
        root.finalizeProbe(runId)
      } else {
        root.drainProbePending()
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (probeProcess.runId !== root.probeRunId) return
        root.probeStdout = text
        root.probeStdoutDone = true
        root.finalizeProbe(probeProcess.runId)
      }
    }
  }

  // ------------------------------------------------------------ read-state

  property int stateRunId: 0
  property bool stateStarted: false
  property bool stateStdoutDone: false
  property bool stateExited: false
  property bool stateSettled: true
  property int stateExitCode: -1
  property int stateExitStatus: -1
  property string stateStdout: ""
  property bool statePending: false

  function drainStatePending() {
    if (statePending && (active || addRunning) && !destroying) {
      statePending = false
      Qt.callLater(function() { if (root && !root.destroying) root.readState() })
    }
  }

  function readState() {
    if (!active && !addRunning) return
    if (readStateProcess.running || !stateSettled) {
      statePending = true
      return
    }
    statePending = false
    stateRunId++
    stateStarted = false
    stateStdoutDone = false
    stateExited = false
    stateSettled = false
    stateExitCode = -1
    stateExitStatus = -1
    stateStdout = ""
    resetProcessTermState(readStateProcess)
    readStateProcess.runId = stateRunId
    readStateProcess.command = ["python3", helperPath, "read-state", usageDir, orderPath]
    readStateProcess.running = true
  }

  // Preserves last-known-good recordsById / providerOrder if helper fails or
  // returns empty, truncated, or malformed output.
  function finalizeReadState(runId) {
    if (stateSettled || runId !== stateRunId || !stateStdoutDone || !stateExited) return
    stateSettled = true
    if (isNormalExit(stateExitCode, stateExitStatus) && stateStdout.trim() !== "" && stateStdout.length <= 2097152) {
      try {
        var parsed = JSON.parse(stateStdout)
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)
            && parsed.records && typeof parsed.records === "object" && !Array.isArray(parsed.records)
            && Array.isArray(parsed.order)) {
          var rawRecords = parsed.records
          var cleanRecords = {}
          var keys = Object.keys(rawRecords).sort()
          for (var i = 0; i < keys.length && i < Model.MAX_PROVIDERS; i++) {
            var key = keys[i]
            var clean = Model.sanitizeRecord(rawRecords[key], key)
            if (clean) cleanRecords[clean.id] = clean
          }
          var rawOrder = parsed.order
          var cleanOrder = []
          for (var j = 0; j < rawOrder.length && j < Model.MAX_PROVIDERS; j++) {
            var oid = Model.safeAgentId(rawOrder[j])
            if (oid !== "" && cleanOrder.indexOf(oid) < 0) cleanOrder.push(oid)
          }
          recordsById = cleanRecords
          providerOrder = cleanOrder
          if (typeof parsed.hostname === "string" && parsed.hostname !== "")
            detectedHostname = parsed.hostname
          skippedRecordCount = Math.max(0, Model.numberValue(parsed.skippedCount))
          stateTruncated = parsed.truncated === true
          nowMs = Date.now()
          dataRevision++
          scheduleLimitsRetry()
          if (active && syncConfigured()) scheduleSync()
        }
      } catch (e) {
        console.warn("corner: agents state parse failed")
      }
    }
    drainStatePending()
  }

  Process {
    id: readStateProcess
    running: false
    property int runId: 0
    property bool termSent: false
    property bool killSent: false
    property double killDeadlineMs: 0
    onStarted: if (!root.stateSettled && runId === root.stateRunId) root.stateStarted = true
    onRunningChanged: {
      if (!running) {
        root.resetProcessTermState(readStateProcess)
        root.scheduleKillEscalation()
        if (!root.stateSettled && runId === root.stateRunId && !root.stateStarted) {
          var failedRun = runId
          Qt.callLater(function() {
            if (!root || root.destroying || root.stateSettled || root.stateRunId !== failedRun || readStateProcess.running || root.stateStarted) return
            root.stateExitCode = -1
            root.stateExitStatus = -1
            root.stateExited = true
            root.stateStdoutDone = true
            root.finalizeReadState(failedRun)
          })
        } else {
          root.drainStatePending()
        }
      }
    }
    onExited: function(code, status) {
      if (runId === root.stateRunId) {
        root.stateExitCode = code
        root.stateExitStatus = status
        root.stateExited = true
        root.finalizeReadState(runId)
      } else {
        root.drainStatePending()
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (readStateProcess.runId !== root.stateRunId) return
        root.stateStdout = text
        root.stateStdoutDone = true
        root.finalizeReadState(readStateProcess.runId)
      }
    }
  }

  // ----------------------------------------------------------------- order

  property string pendingOrderJson: ""

  function moveProvider(id, to) {
    var subscribedIds = subscribedProviders.map(function(p) { return p.providerId })
    var next = Model.moveOrder(subscribedIds, providerOrder, id, to)
    if (!next) return
    providerOrder = next
    dataRevision++
    pendingOrderJson = JSON.stringify(next) + "\n"
    flushOrderWrite()
  }

  function flushOrderWrite() {
    if (orderWriteProcess.running || pendingOrderJson === "") return
    resetProcessTermState(orderWriteProcess)
    orderWriteProcess.payload = pendingOrderJson
    pendingOrderJson = ""
    orderWriteProcess.command = ["python3", helperPath, "write-order", orderPath]
    orderWriteProcess.running = true
  }

  Process {
    id: orderWriteProcess
    running: false
    stdinEnabled: true
    property string payload: ""
    property bool termSent: false
    property bool killSent: false
    property double killDeadlineMs: 0
    onStarted: {
      if (payload !== "") {
        write(payload)
        payload = ""
      }
    }
    onRunningChanged: {
      if (!running) {
        payload = ""
        root.resetProcessTermState(orderWriteProcess)
        root.scheduleKillEscalation()
        if (root.pendingOrderJson !== "" && !root.destroying) Qt.callLater(function() { if (root && !root.destroying) root.flushOrderWrite() })
      }
    }
    onExited: {
      payload = ""
      if (root.pendingOrderJson !== "" && !root.destroying) Qt.callLater(function() { if (root && !root.destroying) root.flushOrderWrite() })
    }
  }

  // --------------------------------------------------------------- refresh

  Timer {
    id: refreshTimer
    interval: root.nearLimit ? Math.min(180, root.refreshIntervalSec) * 1000 : root.refreshIntervalSec * 1000
    running: root.active
    repeat: true
    triggeredOnStart: false
    onTriggered: root.runUpdate(root.nearLimit ? "limits" : "normal")
  }

  Timer {
    id: limitsRetry
    interval: 30000
    repeat: false
    onTriggered: if (root.active && root.retryAgentIds.length > 0) root.runUpdate("limits", root.retryAgentIds)
  }

  Timer {
    id: clockTick
    interval: 30000
    running: root.active && (root.panelVisible || root.subscribedProviders.length > 0)
    repeat: true
    onTriggered: root.nowMs = Date.now()
  }

  function scheduleLimitsRetry() {
    if (!active) {
      retryAgentIds = []
      limitsRetry.stop()
      return
    }
    var advising = Model.advisingRetryIds(recordsById, settings)
    retryAgentIds = advising
    if (advising.length > 0) limitsRetry.restart()
    else limitsRetry.stop()
  }

  property int updateRunId: 0
  property bool updateStarted: false
  property bool updateStdoutDone: false
  property bool updateExited: false
  property bool updateSettled: true
  property int updateExitCode: -1
  property int updateExitStatus: -1
  property string updateStdout: ""

  function drainPendingUpdate() {
    if (pendingUpdateKind !== "" && (active || addRunning) && !destroying) {
      var nextKind = pendingUpdateKind
      pendingUpdateKind = ""
      Qt.callLater(function() { if (root && !root.destroying) root.runUpdate(nextKind) })
    }
  }

  function updateCommand(kind, agentIds) {
    var command = ["python3", helperPath, "run-update"]
    if (kind === "force") command.push("--force")
    if (kind === "limits") command.push("--limits-only")
    var providers = settings && settings.providers ? settings.providers : ({})
    for (var id in providers) {
      var safeId = Model.safeAgentId(id)
      if (safeId !== "" && providers[id] && providers[id].enabled === false)
        command.push("--except", safeId)
    }
    if (Array.isArray(agentIds)) {
      for (var i = 0; i < agentIds.length; i++) {
        var targetId = Model.safeAgentId(agentIds[i])
        if (targetId !== "") command.push(targetId)
      }
    }
    return command
  }

  function runUpdate(kind, agentIds) {
    if (!active && !addRunning) return
    if (updateProcess.running || !updateSettled) {
      if (kind === "force" || pendingUpdateKind === "") pendingUpdateKind = kind
      return
    }
    updateRunId++
    updateStarted = false
    updateStdoutDone = false
    updateExited = false
    updateSettled = false
    updateExitCode = -1
    updateExitStatus = -1
    updateStdout = ""
    resetProcessTermState(updateProcess)
    updateProcess.runId = updateRunId
    updateProcess.command = updateCommand(kind, agentIds)
    updateProcess.running = true
  }

  function finalizeUpdate(runId) {
    if (updateSettled || runId !== updateRunId || !updateStdoutDone || !updateExited) return
    updateSettled = true
    if (isNormalExit(updateExitCode, updateExitStatus) && updateStdout.trim() !== "" && updateStdout.length <= 4096) {
      try {
        var parsed = JSON.parse(updateStdout)
        if (parsed && parsed.unavailable === true) {
          cliAvailable = false
          cliChecked = true
          return
        }
        readState()
      } catch (e) {}
    }
    drainPendingUpdate()
  }

  Process {
    id: updateProcess
    running: false
    property int runId: 0
    property bool termSent: false
    property bool killSent: false
    property double killDeadlineMs: 0
    onStarted: if (!root.updateSettled && runId === root.updateRunId) root.updateStarted = true
    onRunningChanged: {
      if (!running) {
        root.resetProcessTermState(updateProcess)
        root.scheduleKillEscalation()
        if (!root.updateSettled && runId === root.updateRunId && !root.updateStarted) {
          var failedRun = runId
          Qt.callLater(function() {
            if (!root || root.destroying || root.updateSettled || root.updateRunId !== failedRun || updateProcess.running || root.updateStarted) return
            root.updateExitCode = -1
            root.updateExitStatus = -1
            root.updateExited = true
            root.updateStdoutDone = true
            root.finalizeUpdate(failedRun)
          })
        } else {
          root.drainPendingUpdate()
        }
      }
    }
    onExited: function(code, status) {
      if (runId === root.updateRunId) {
        root.updateExitCode = code
        root.updateExitStatus = status
        root.updateExited = true
        root.finalizeUpdate(runId)
      } else {
        root.drainPendingUpdate()
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (updateProcess.runId !== root.updateRunId) return
        root.updateStdout = text
        root.updateStdoutDone = true
        root.finalizeUpdate(updateProcess.runId)
      }
    }
  }

  function refresh() { refreshAll(true) }
  function refreshAll(force) { runUpdate(force === true ? "force" : "normal") }
  function refreshLimits() { runUpdate("limits") }

  // ------------------------------------------------------------------ sync

  Timer {
    id: syncDebounce
    interval: 1000
    repeat: false
    onTriggered: root.runSync()
  }

  function handleSyncSettingsChanged() {
    if (active && syncConfigured()) {
      scheduleSync()
    } else {
      syncDebounce.stop()
      syncRequestedWhileRunning = false
      syncRunId++
      syncSettled = true
      syncRunning = false
      terminateProcess(syncProcess)
      aggregateData = ({})
      syncStatusText = ""
      syncSkippedCount = 0
      syncTruncated = false
      syncRevision++
    }
  }

  function scheduleSync() {
    if (!active || !syncConfigured()) return
    syncDebounce.restart()
  }

  property int syncRunId: 0
  property bool syncStarted: false
  property bool syncStdoutDone: false
  property bool syncExited: false
  property bool syncSettled: true
  property int syncExitCode: -1
  property int syncExitStatus: -1
  property string syncStdout: ""

  function drainSyncPending() {
    if (syncRequestedWhileRunning && active && syncConfigured() && !destroying) {
      syncRequestedWhileRunning = false
      Qt.callLater(function() { if (root && !root.destroying) root.runSync() })
    }
  }

  function runSync() {
    if (!active || !syncConfigured()) return
    if (syncProcess.running || !syncSettled) {
      syncRequestedWhileRunning = true
      return
    }
    syncRequestedWhileRunning = false
    syncStatusText = ""
    syncRunId++
    syncStarted = false
    syncStdoutDone = false
    syncExited = false
    syncSettled = false
    syncExitCode = -1
    syncExitStatus = -1
    syncStdout = ""
    syncRunning = true
    var snapshot = Model.localSnapshot(recordsById, settings, syncEffectiveDeviceId, new Date().toISOString())
    resetProcessTermState(syncProcess)
    syncProcess.runId = syncRunId
    syncProcess.payload = JSON.stringify(snapshot) + "\n"
    syncProcess.command = ["python3", helperPath, "sync-snapshots", syncEffectiveDir, syncEffectiveFileName]
    syncProcess.running = true
  }

  // Preserves last-known-good aggregateData on failure or invalid output.
  function finalizeSync(runId) {
    if (syncSettled || runId !== syncRunId || !syncStdoutDone || !syncExited) return
    syncSettled = true
    syncRunning = false
    if (!isNormalExit(syncExitCode, syncExitStatus) || syncStdout.trim() === "" || syncStdout.length > 1048576) {
      if (active && syncConfigured()) syncStatusText = Model.translate(Commons.I18n, "agents.syncScanFailed", "Usage sync scan failed")
    } else {
      try {
        var parsed = JSON.parse(syncStdout)
        if (!parsed || typeof parsed !== "object" || !Array.isArray(parsed.snapshots))
          throw new Error("invalid sync payload")
        aggregateData = Model.aggregateSnapshots(parsed.snapshots, new Date())
        syncSkippedCount = Math.max(0, Model.numberValue(parsed.skippedCount))
        syncTruncated = parsed.truncated === true
        syncStatusText = ""
        syncRevision++
      } catch (e) {
        if (active && syncConfigured()) syncStatusText = Model.translate(Commons.I18n, "agents.syncScanFailed", "Usage sync scan failed")
      }
    }
    drainSyncPending()
  }

  Process {
    id: syncProcess
    running: false
    stdinEnabled: true
    property int runId: 0
    property string payload: ""
    property bool termSent: false
    property bool killSent: false
    property double killDeadlineMs: 0
    onStarted: {
      if (!root.syncSettled && runId === root.syncRunId) root.syncStarted = true
      if (payload !== "") {
        write(payload)
        payload = ""
      }
    }
    onRunningChanged: {
      if (!running) {
        payload = ""
        root.resetProcessTermState(syncProcess)
        root.scheduleKillEscalation()
        if (!root.syncSettled && runId === root.syncRunId && !root.syncStarted) {
          var failedRun = runId
          Qt.callLater(function() {
            if (!root || root.destroying || root.syncSettled || root.syncRunId !== failedRun || syncProcess.running || root.syncStarted) return
            root.syncExitCode = -1
            root.syncExitStatus = -1
            root.syncExited = true
            root.syncStdoutDone = true
            root.finalizeSync(failedRun)
          })
        } else {
          root.syncRunning = false
          root.drainSyncPending()
        }
      }
    }
    onExited: function(code, status) {
      payload = ""
      if (runId === root.syncRunId) {
        root.syncExitCode = code
        root.syncExitStatus = status
        root.syncExited = true
        root.finalizeSync(runId)
      } else {
        root.syncRunning = false
        root.drainSyncPending()
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (syncProcess.runId !== root.syncRunId) return
        root.syncStdout = text
        root.syncStdoutDone = true
        root.finalizeSync(syncProcess.runId)
      }
    }
  }

  // ------------------------------------------------------- account actions

  property var actionQueue: []
  property var activeActionMeta: null
  property int actionRunId: 0
  property bool actionStarted: false
  property bool actionStdoutDone: false
  property bool actionExited: false
  property bool actionSettled: true
  property int actionExitCode: -1
  property int actionExitStatus: -1
  property string actionStdout: ""

  function drainActionQueue() {
    if (active && actionQueue.length > 0 && !actionProcess.running && actionSettled && !destroying)
      Qt.callLater(function() { if (root && !root.destroying) root.flushActionQueue() })
  }

  function queueAction(argv, refreshKind, targetProvider) {
    if (!active) return
    actionQueue = actionQueue.concat([{ argv: argv, refreshKind: refreshKind || "", targetProvider: targetProvider || "" }])
    flushActionQueue()
  }

  function flushActionQueue() {
    if (!active || actionProcess.running || !actionSettled || actionQueue.length === 0) return
    var next = actionQueue[0]
    actionQueue = actionQueue.slice(1)
    actionRunId++
    actionStarted = false
    actionStdoutDone = false
    actionExited = false
    actionSettled = false
    actionExitCode = -1
    actionExitStatus = -1
    actionStdout = ""
    activeActionMeta = {
      runId: actionRunId,
      refreshKind: next.refreshKind,
      targetProvider: next.targetProvider
    }
    resetProcessTermState(actionProcess)
    actionProcess.runId = actionRunId
    actionProcess.command = next.argv
    actionProcess.running = true
  }

  function finalizeAction(runId) {
    if (actionSettled || runId !== actionRunId || !actionStdoutDone || !actionExited) return
    actionSettled = true
    var meta = activeActionMeta && activeActionMeta.runId === runId ? activeActionMeta : null
    activeActionMeta = null

    var ok = false
    var timedOut = false
    var unavailable = false
    if (isNormalExit(actionExitCode, actionExitStatus) && actionStdout.trim() !== "" && actionStdout.length <= 4096) {
      try {
        var parsed = JSON.parse(actionStdout)
        ok = !!(parsed && parsed.ok === true)
        timedOut = !!(parsed && parsed.timedOut === true)
        unavailable = !!(parsed && parsed.unavailable === true)
      } catch (e) {
        ok = false
      }
    }
    if (ok) {
      actionError = ""
      if (meta && meta.refreshKind === "limits") {
        runUpdate("limits", meta.targetProvider !== "" ? [meta.targetProvider] : null)
      } else {
        readState()
      }
    } else {
      actionError = unavailable
        ? "Account action unavailable"
        : (timedOut ? "Account action timed out" : "Account action failed")
      actionErrorSerial++
      readState()
    }
    drainActionQueue()
  }

  Process {
    id: actionProcess
    running: false
    property int runId: 0
    property bool termSent: false
    property bool killSent: false
    property double killDeadlineMs: 0
    onStarted: if (!root.actionSettled && runId === root.actionRunId) root.actionStarted = true
    onRunningChanged: {
      if (!running) {
        root.resetProcessTermState(actionProcess)
        root.scheduleKillEscalation()
        if (!root.actionSettled && runId === root.actionRunId && !root.actionStarted) {
          var failedRun = runId
          Qt.callLater(function() {
            if (!root || root.destroying || root.actionSettled || root.actionRunId !== failedRun || actionProcess.running || root.actionStarted) return
            root.actionExitCode = -1
            root.actionExitStatus = -1
            root.actionExited = true
            root.actionStdoutDone = true
            root.finalizeAction(failedRun)
          })
        } else {
          root.drainActionQueue()
        }
      }
    }
    onExited: function(code, status) {
      if (runId === root.actionRunId) {
        root.actionExitCode = code
        root.actionExitStatus = status
        root.actionExited = true
        root.finalizeAction(runId)
      } else {
        root.drainActionQueue()
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (actionProcess.runId !== root.actionRunId) return
        root.actionStdout = text
        root.actionStdoutDone = true
        root.finalizeAction(actionProcess.runId)
      }
    }
  }

  function renameAccount(p, account, label) {
    if (!p || !account) return
    if (cliChecked && !accountRenameAvailable) {
      actionError = "Account action unavailable"
      actionErrorSerial++
      return
    }
    var safeId = Model.safeAgentId(p.providerId)
    var accountId = Model.safeAccountId(String(account.id || ""), false)
    var cleanLabel = Model.safeAccountLabel(label)
    if (safeId === "" || accountId === "" || cleanLabel === "") {
      actionError = "Invalid account name"
      actionErrorSerial++
      return
    }
    queueAction(["python3", helperPath, "run-account-action", "rename", safeId, accountId, cleanLabel], "read", safeId)
  }

  function useAccount(p, account) {
    if (!p || !account || account.active) return
    if (cliChecked && !accountUseAvailable) {
      actionError = "Account action unavailable"
      actionErrorSerial++
      return
    }
    var safeId = Model.safeAgentId(p.providerId)
    var accountId = Model.safeAccountId(String(account.id || ""), false)
    if (safeId === "" || accountId === "") {
      actionError = "Invalid account identifier"
      actionErrorSerial++
      return
    }
    queueAction(["python3", helperPath, "run-account-action", "use", safeId, accountId], "limits", safeId)
  }

  function setSwitchMode(p, mode) {
    if (!p || Model.qmlList(p.accounts, Model.MAX_ACCOUNTS).length < 2) return
    if (cliChecked && !accountModeAvailable) {
      actionError = "Account action unavailable"
      actionErrorSerial++
      return
    }
    var safeId = Model.safeAgentId(p.providerId)
    if (safeId === "" || (mode !== "auto" && mode !== "manual")) return
    var current = p.accountSwitch && p.accountSwitch.mode === "auto" ? "auto" : "manual"
    if (mode === current) return
    queueAction(["python3", helperPath, "run-account-action", "mode", safeId, mode], "limits", safeId)
  }

  function setSwitchThreshold(p, threshold) {
    if (!p || Model.qmlList(p.accounts, Model.MAX_ACCOUNTS).length < 2) return
    if (cliChecked && !accountThresholdAvailable) {
      actionError = "Account action unavailable"
      actionErrorSerial++
      return
    }
    var safeId = Model.safeAgentId(p.providerId)
    var clean = Model.safeSwitchThreshold(threshold)
    if (safeId === "" || clean < 50) {
      actionError = "Threshold must be between 50% and 100%"
      actionErrorSerial++
      return
    }
    var current = p.accountSwitch ? Number(p.accountSwitch.threshold || 95) : 95
    if (clean === current) return
    queueAction(["python3", helperPath, "run-account-action", "threshold", safeId, String(clean)], "limits", safeId)
  }

  // ------------------------------------------------------------ onboarding

  property int checkRunId: 0
  property bool checkStarted: false
  property bool checkStdoutDone: false
  property bool checkExited: false
  property bool checkSettled: true
  property int checkExitCode: -1
  property int checkExitStatus: -1
  property string checkStdout: ""
  property bool checkPending: false

  function drainCheckPending() {
    if (checkPending && (active || panelVisible) && !destroying) {
      checkPending = false
      Qt.callLater(function() { if (root && !root.destroying) root.checkAccounts() })
    }
  }

  function checkAccounts() {
    if (!active && !panelVisible) return
    if (checkProcess.running || !checkSettled) {
      checkPending = true
      return
    }
    checkPending = false
    checkRunId++
    checkStarted = false
    checkStdoutDone = false
    checkExited = false
    checkSettled = false
    checkExitCode = -1
    checkExitStatus = -1
    checkStdout = ""
    resetProcessTermState(checkProcess)
    checkProcess.runId = checkRunId
    checkProcess.command = ["python3", helperPath, "run-check"]
    checkProcess.running = true
  }

  function finalizeCheck(runId) {
    if (checkSettled || runId !== checkRunId || !checkStdoutDone || !checkExited) return
    checkSettled = true
    if (isNormalExit(checkExitCode, checkExitStatus) && checkStdout.trim() !== "" && checkStdout.length <= 16384) {
      try {
        var parsed = JSON.parse(checkStdout)
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          if (parsed.checks && typeof parsed.checks === "object" && !Array.isArray(parsed.checks)) {
            addChecks = parsed.checks
          }
          if (parsed.available === false) accountAddAvailable = false
        }
      } catch (e) {}
    }
    drainCheckPending()
  }

  Process {
    id: checkProcess
    running: false
    property int runId: 0
    property bool termSent: false
    property bool killSent: false
    property double killDeadlineMs: 0
    onStarted: if (!root.checkSettled && runId === root.checkRunId) root.checkStarted = true
    onRunningChanged: {
      if (!running) {
        root.resetProcessTermState(checkProcess)
        root.scheduleKillEscalation()
        if (!root.checkSettled && runId === root.checkRunId && !root.checkStarted) {
          var failedRun = runId
          Qt.callLater(function() {
            if (!root || root.destroying || root.checkSettled || root.checkRunId !== failedRun || checkProcess.running || root.checkStarted) return
            root.checkExitCode = -1
            root.checkExitStatus = -1
            root.checkExited = true
            root.checkStdoutDone = true
            root.finalizeCheck(failedRun)
          })
        } else {
          root.drainCheckPending()
        }
      }
    }
    onExited: function(code, status) {
      if (runId === root.checkRunId) {
        root.checkExitCode = code
        root.checkExitStatus = status
        root.checkExited = true
        root.finalizeCheck(runId)
      } else {
        root.drainCheckPending()
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (checkProcess.runId !== root.checkRunId) return
        root.checkStdout = text
        root.checkStdoutDone = true
        root.finalizeCheck(checkProcess.runId)
      }
    }
  }

  function addAccount() {
    if (addStage === "running") return
    addStage = "pick"
    addChecks = ({})
    checkAccounts()
  }

  function chooseAddProvider(id) {
    var state = addChecks[id] || ""
    if (state === "") return
    addProvider = id
    if (state === "additional") addStage = "name"
    else startAdd("")
  }

  function launchAddCommand(cmd) {
    addRunId++
    var token = addRunId
    if (addProcess.running) {
      // Previous cancelled session is still shutting down; queue restart until it exits.
      pendingAddSpec = { runId: token, cmd: cmd }
      if (!addProcess.termSent) {
        addProcess.termSent = true
        addProcess.killSent = false
        addProcess.signal(15)
        addKillTimer.restart()
      }
      return
    }
    pendingAddSpec = null
    addKillTimer.stop()
    addProcess.termSent = false
    addProcess.killSent = false
    addProcess.runId = token
    addProcess.command = cmd
    addProcess.running = true
  }

  function startAdd(label) {
    var safeId = Model.safeAgentId(addProvider)
    if (safeId !== "claude" && safeId !== "codex" && safeId !== "grok") return
    var trimmed = String(label || "").trim()
    var cleanLabel = ""
    if (trimmed !== "") {
      cleanLabel = Model.safeAccountLabel(trimmed)
      if (cleanLabel === "") {
        addResult = "Invalid account name"
        addStage = "error"
        return
      }
    }
    addPrivate = (addChecks[safeId] || "") === "additional"
    addStatus = Model.translate(Commons.I18n, "agents.starting", "Starting…")
    addCode = ""
    addUrl = ""
    addNeedsPaste = safeId === "claude"
    addResult = ""
    addStage = "running"
    var cmd = ["python3", helperPath, "run-add", safeId]
    if (cleanLabel !== "") cmd.push(cleanLabel)
    launchAddCommand(cmd)
  }

  function signInAgain(p, account) {
    if (!p || addStage === "running") return
    var safeId = Model.safeAgentId(p.providerId)
    if (safeId !== "claude" && safeId !== "codex" && safeId !== "grok") return
    var targetAccount = ":primary"
    if (account && account.primary !== true) {
      targetAccount = Model.safeAccountId(String(account.id || ""), false)
      if (targetAccount === "") {
        addResult = "Invalid account identifier"
        addStage = "error"
        return
      }
    }
    addProvider = safeId
    addPrivate = !!account && account.primary !== true
    addStatus = Model.translate(Commons.I18n, "agents.starting", "Starting…")
    addCode = ""
    addUrl = ""
    addNeedsPaste = safeId === "claude"
    addResult = ""
    addStage = "running"
    launchAddCommand(["python3", helperPath, "run-add", "--reauth", targetAccount, safeId])
  }

  function cancelAdd() {
    addRunId++
    pendingAddSpec = null
    addDoneTimer.stop()
    addStage = ""
    addStatus = ""
    addCode = ""
    addUrl = ""
    addResult = ""
    addNeedsPaste = false
    if (addProcess.running && !addProcess.termSent) {
      addProcess.termSent = true
      addProcess.killSent = false
      addProcess.signal(15)
      addKillTimer.restart()
    }
  }

  function submitPaste(code) {
    if (!addProcess.running || addProcess.runId !== addRunId) return
    var clean = Model.safeAuthPaste(String(code === undefined || code === null ? "" : code))
    if (clean === "") return
    // Never log pasted authentication codes.
    addProcess.write(clean + "\n")
    addStatus = Model.translate(Commons.I18n, "agents.checkingCode", "Checking the code…")
  }

  function reopenSignIn() {
    var safeUrl = Model.safeHttpsUrl(addUrl)
    if (safeUrl === "") return
    Quickshell.execDetached(addPrivate
      ? ["omarchy-launch-browser", "--private", safeUrl]
      : ["omarchy-launch-browser", safeUrl])
  }

  function handleAddEvent(line) {
    var trimmed = String(line || "").trim()
    if (trimmed === "" || trimmed.length > 4096) return
    var evt = null
    try { evt = JSON.parse(trimmed) } catch (e) { return }
    if (!evt || typeof evt !== "object") return
    var isFallback = evt.fallback === true
    if (evt.type === "status") {
      addStatus = isFallback ? Model.translate(Commons.I18n, "agents.starting", "Starting…") : String(evt.text || "")
    } else if (evt.type === "done" || evt.type === "error") {
      addResult = isFallback && evt.type === "error"
        ? Model.translate(Commons.I18n, "agents.signInUnfinished", "The sign-in didn't finish.")
        : String(evt.text || "")
      addStage = evt.type
      if (evt.type === "done") {
        refreshLimits()
        addDoneTimer.restart()
        if (enabledProviders.length === 0) {
          addChecks = ({})
          checkAccounts()
        }
      }
    } else if (evt.type === "code") {
      addCode = String(evt.code || "")
    } else if (evt.type === "paste") {
      addNeedsPaste = true
    } else if (evt.type === "url") {
      var safeUrl = Model.safeHttpsUrl(evt.url)
      if (safeUrl !== "" && addUrl === "") addUrl = safeUrl
    }
  }

  Timer {
    id: addKillTimer
    interval: 2500
    repeat: false
    onTriggered: {
      if (addProcess.running && addProcess.runId !== root.addRunId && !addProcess.killSent) {
        addProcess.killSent = true
        addProcess.signal(9)
      }
    }
  }

  function handleAddProcessFinished(exitedRun) {
    addKillTimer.stop()
    addProcess.termSent = false
    addProcess.killSent = false
    if (exitedRun === root.addRunId && root.addStage === "running") {
      root.addResult = Model.translate(Commons.I18n, "agents.signInUnfinished", "The sign-in didn't finish.")
      root.addStage = "error"
    }
    if (root.pendingAddSpec && root.pendingAddSpec.runId === root.addRunId) {
      var spec = root.pendingAddSpec
      root.pendingAddSpec = null
      Qt.callLater(function() {
        if (!root || root.destroying || root.addRunId !== spec.runId || root.addStage !== "running" || addProcess.running) return
        addProcess.termSent = false
        addProcess.killSent = false
        addProcess.runId = spec.runId
        addProcess.command = spec.cmd
        addProcess.running = true
      })
    }
  }

  Process {
    id: addProcess
    running: false
    stdinEnabled: true
    property int runId: 0
    property bool exitHandled: false
    property bool termSent: false
    property bool killSent: false
    onRunningChanged: {
      if (running) {
        exitHandled = false
      } else if (!exitHandled) {
        exitHandled = true
        root.handleAddProcessFinished(runId)
      }
    }
    stdout: SplitParser {
      onRead: function(line) {
        if (addProcess.runId !== root.addRunId) return
        root.handleAddEvent(line)
      }
    }
    onExited: {
      if (exitHandled) return
      exitHandled = true
      root.handleAddProcessFinished(addProcess.runId)
    }
  }

  Timer {
    id: addDoneTimer
    interval: 2500
    onTriggered: if (root.addStage === "done" && root.enabledProviders.length > 0) root.addStage = ""
  }

  // Formatting proxies matching stock Main.qml surface.
  function formatTokenCount(n) {
    return Model.formatTokenCount(n, Commons.I18n.formatNumber)
  }

  function friendlyModelName(id) {
    return Model.friendlyModelName(id, Model.translate(Commons.I18n, "agents.unknownModel", "Unknown"))
  }
}
