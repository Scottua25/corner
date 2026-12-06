import QtQuick
import Quickshell.Io
import "Model.js" as Model

// Runs curl with hard pre-buffering byte limits (--max-filesize), user
// curlrc disabled (-q), stderr discarded, HTTP 200 verification, and
// synchronized process-exit + stdout-completion checks so failed, non-200,
// truncated, or oversized transfers are never parsed or accepted regardless
// of signal arrival order.
Process {
  id: fetchProc

  property int maxBytes: Model.RESPONSE_LIMITS.ipLocation
  property int timeoutSeconds: 5
  property string curlBinary: "curl"
  property string userAgent: ""
  // Shared with the owning panel: "unknown" | "checking" | "supported" | "unsupported"
  property string curlSupportState: "supported"

  property int runId: 0
  property int activeRunId: 0
  property bool hasStarted: false
  property bool hasExited: false
  property bool hasStreamFinished: false
  property bool settled: false
  property int lastExitCode: -1
  property int lastExitStatus: -1
  property string collectedText: ""
  property int collectedBytes: 0
  property string pendingUrl: ""
  readonly property bool busy: running || pendingUrl !== ""

  signal curlCheckNeeded()
  signal completed(bool ok, string responseText, int exitCode)

  function prepareRun() {
    runId += 1
    activeRunId = runId
    hasStarted = false
    hasExited = false
    hasStreamFinished = false
    settled = false
    lastExitCode = -1
    lastExitStatus = -1
    collectedText = ""
    collectedBytes = 0
  }

  function launchUrl(url) {
    prepareRun()
    command = Model.buildCurlCommand(url, timeoutSeconds, maxBytes, curlBinary, userAgent)
    running = true
  }

  function startUrl(url) {
    if (running || pendingUrl !== "") cancel()
    if (curlSupportState === "unsupported") {
      prepareRun()
      finish(false, "", -1)
      return
    }
    if (curlSupportState !== "supported") {
      pendingUrl = String(url || "")
      curlCheckNeeded()
      return
    }
    launchUrl(url)
  }

  onCurlSupportStateChanged: {
    if (pendingUrl === "") return
    if (curlSupportState === "supported") {
      let url = pendingUrl
      pendingUrl = ""
      launchUrl(url)
    } else if (curlSupportState === "unsupported") {
      pendingUrl = ""
      prepareRun()
      finish(false, "", -1)
    }
  }

  function cancel() {
    pendingUrl = ""
    runId += 1
    activeRunId = 0
    hasStarted = false
    hasExited = false
    hasStreamFinished = false
    settled = true
    lastExitCode = -1
    lastExitStatus = -1
    collectedText = ""
    collectedBytes = 0
    if (running) running = false
  }

  function finish(ok, body, code) {
    let emitToken = runId
    settled = true
    activeRunId = 0
    collectedText = ""
    collectedBytes = 0
    let payload = ok ? body : ""
    Qt.callLater(function() {
      if (fetchProc.runId === emitToken) fetchProc.completed(ok, payload, code)
    })
  }

  function maybeComplete(expectedRunId) {
    if (settled || expectedRunId === 0 || expectedRunId !== activeRunId) return
    if (!hasExited) return
    if (lastExitStatus !== Model.CURL_NORMAL_EXIT || lastExitCode !== 0) {
      finish(false, "", lastExitCode)
      return
    }
    if (!hasStreamFinished) return
    let maxStdoutBytes = maxBytes + Model.HTTP_STATUS_TRAILER_BYTES
    if (!Model.isTransferAccepted(lastExitCode, lastExitStatus, collectedBytes, maxStdoutBytes)) {
      finish(false, "", lastExitCode)
      return
    }
    let extracted = Model.extractHttpResponse(collectedText, collectedBytes, maxBytes)
    finish(extracted.ok, extracted.body, lastExitCode)
  }

  function handleExit(exitCode, exitStatus) {
    let expectedRunId = activeRunId
    if (settled || expectedRunId === 0 || !hasStarted) return
    hasExited = true
    lastExitCode = exitCode
    lastExitStatus = exitStatus
    maybeComplete(expectedRunId)
  }

  function handleStdout(rawText, rawData) {
    let expectedRunId = activeRunId
    if (settled || expectedRunId === 0 || !hasStarted) return
    hasStreamFinished = true
    let hasBytes = rawData !== undefined && rawData !== null && typeof rawData.byteLength === "number"
    let byteCount = hasBytes ? rawData.byteLength : Model.utf8ByteLength(String(rawText || ""))
    let maxStdoutBytes = maxBytes + Model.HTTP_STATUS_TRAILER_BYTES
    collectedBytes = byteCount
    collectedText = byteCount <= maxStdoutBytes ? String(rawText || "") : ""
    maybeComplete(expectedRunId)
  }

  onStarted: {
    if (!settled && activeRunId !== 0) hasStarted = true
  }

  onExited: function(exitCode, exitStatus) {
    handleExit(exitCode, exitStatus)
  }

  onRunningChanged: {
    if (!running && !settled && activeRunId !== 0 && !hasStarted) {
      let failedRunId = activeRunId
      Qt.callLater(function() {
        if (fetchProc.settled || fetchProc.activeRunId !== failedRunId || fetchProc.running || fetchProc.hasStarted) return
        fetchProc.finish(false, "", -1)
      })
    }
  }

  stdout: StdioCollector {
    waitForEnd: true
    onStreamFinished: fetchProc.handleStdout(text, data)
  }
}
