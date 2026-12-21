import QtQuick
import Quickshell.Io

// Synchronized Process runner with:
// - Pre-buffering stdout byte cap (head -c maxBytes+1, stderr discarded) when
//   wrapStdoutBound is true, plus secondary StdioCollector byte verification.
// - Process.onExited + StdioCollector.onStreamFinished synchronization in
//   either arrival order.
// - Monotonic runId / activeRunId guards against stale callbacks and
//   cancellation collisions.
// - Spawn failure detection via onRunningChanged when !hasStarted.
// - Execution deadline timer and bounded SIGTERM -> SIGKILL escalation.
Process {
  id: proc

  property int maxBytes: 65536
  property bool wrapStdoutBound: true
  property bool emitOutputOnFailure: false
  property int timeoutMs: 10000
  property int killDelayMs: 2500

  property int runId: 0
  property int activeRunId: 0
  property bool termSent: false
  property bool killSent: false
  property bool hasStarted: false
  property bool hasExited: false
  property bool hasStreamFinished: false
  property bool settled: true
  property int lastExitCode: -1
  property int lastExitStatus: -1
  property string collectedText: ""
  property int collectedBytes: 0
  property string activeStdinPayload: ""
  property var pendingCommand: null
  readonly property bool busy: running || !settled || pendingCommand !== null

  signal completed(bool ok, string output, int exitCode, bool timedOut)

  readonly property string _boundWrapper:
    "cancelled=0\n" +
    "in_wait=0\n" +
    "cpid=\"\"\n" +
    "hpid=\"\"\n" +
    "terminate_all() {\n" +
    "  trap '' TERM INT\n" +
    "  if [ -n \"$hpid\" ]; then kill -TERM \"$hpid\" 2>/dev/null; fi\n" +
    "  if [ -n \"$cpid\" ]; then\n" +
    "    kill -TERM -- \"-$cpid\" \"$cpid\" 2>/dev/null\n" +
    "    for _ in 1 2 3 4 5; do\n" +
    "      kill -0 -- \"-$cpid\" 2>/dev/null || kill -0 \"$cpid\" 2>/dev/null || break\n" +
    "      sleep 0.1\n" +
    "    done\n" +
    "    kill -KILL -- \"-$cpid\" \"$cpid\" 2>/dev/null\n" +
    "  fi\n" +
    "  if [ -n \"$hpid\" ]; then kill -KILL \"$hpid\" 2>/dev/null; fi\n" +
    "  wait 2>/dev/null\n" +
    "  exit 143\n" +
    "}\n" +
    "on_signal() {\n" +
    "  cancelled=1\n" +
    "  if [ \"$in_wait\" -eq 1 ]; then terminate_all; fi\n" +
    "}\n" +
    "trap on_signal TERM INT\n" +
    "limit=\"$1\"; shift\n" +
    "[ \"$cancelled\" -eq 0 ] || exit 143\n" +
    "exec 3< <(exec setsid \"$@\" </dev/null 2>/dev/null)\n" +
    "cpid=$!\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "head -c \"$limit\" <&3 &\n" +
    "hpid=$!\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "in_wait=1\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "wait \"$hpid\"\n" +
    "hrc=$?\n" +
    "in_wait=0\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "exec 3<&-\n" +
    "in_wait=1\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "wait \"$cpid\"\n" +
    "crc=$?\n" +
    "in_wait=0\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "if kill -0 -- \"-$cpid\" 2>/dev/null; then\n" +
    "  kill -TERM -- \"-$cpid\" 2>/dev/null\n" +
    "  sleep 0.1\n" +
    "  kill -KILL -- \"-$cpid\" 2>/dev/null\n" +
    "fi\n" +
    "if [ \"$crc\" -ne 0 ]; then exit \"$crc\"; fi\n" +
    "exit \"$hrc\""

  readonly property string _boundWrapperWithStdin:
    "cancelled=0\n" +
    "in_wait=0\n" +
    "cpid=\"\"\n" +
    "hpid=\"\"\n" +
    "terminate_all() {\n" +
    "  trap '' TERM INT\n" +
    "  exec 4<&- 2>/dev/null || true\n" +
    "  if [ -n \"$hpid\" ]; then kill -TERM \"$hpid\" 2>/dev/null; fi\n" +
    "  if [ -n \"$cpid\" ]; then\n" +
    "    kill -TERM -- \"-$cpid\" \"$cpid\" 2>/dev/null\n" +
    "    for _ in 1 2 3 4 5; do\n" +
    "      kill -0 -- \"-$cpid\" 2>/dev/null || kill -0 \"$cpid\" 2>/dev/null || break\n" +
    "      sleep 0.1\n" +
    "    done\n" +
    "    kill -KILL -- \"-$cpid\" \"$cpid\" 2>/dev/null\n" +
    "  fi\n" +
    "  if [ -n \"$hpid\" ]; then kill -KILL \"$hpid\" 2>/dev/null; fi\n" +
    "  wait 2>/dev/null\n" +
    "  exit 143\n" +
    "}\n" +
    "on_signal() {\n" +
    "  cancelled=1\n" +
    "  if [ \"$in_wait\" -eq 1 ]; then terminate_all; fi\n" +
    "}\n" +
    "trap on_signal TERM INT\n" +
    "limit=\"$1\"; shift\n" +
    "[ \"$cancelled\" -eq 0 ] || exit 143\n" +
    "exec 4<&0\n" +
    "exec 3< <(exec setsid \"$@\" <&4 4<&- 2>/dev/null)\n" +
    "cpid=$!\n" +
    "exec 4<&-\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "head -c \"$limit\" <&3 &\n" +
    "hpid=$!\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "in_wait=1\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "wait \"$hpid\"\n" +
    "hrc=$?\n" +
    "in_wait=0\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "exec 3<&-\n" +
    "in_wait=1\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "wait \"$cpid\"\n" +
    "crc=$?\n" +
    "in_wait=0\n" +
    "[ \"$cancelled\" -eq 0 ] || terminate_all\n" +
    "if kill -0 -- \"-$cpid\" 2>/dev/null; then\n" +
    "  kill -TERM -- \"-$cpid\" 2>/dev/null\n" +
    "  sleep 0.1\n" +
    "  kill -KILL -- \"-$cpid\" 2>/dev/null\n" +
    "fi\n" +
    "if [ \"$crc\" -ne 0 ]; then exit \"$crc\"; fi\n" +
    "exit \"$hrc\""

  function isNormalExit(code, status) {
    return code === 0 && (status === undefined || status === null || status === 0)
  }

  function utf8ByteLength(str) {
    let text = String(str || "")
    let bytes = 0
    for (let i = 0; i < text.length; i++) {
      let code = text.charCodeAt(i)
      if (code < 0x80) bytes += 1
      else if (code < 0x800) bytes += 2
      else if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
        bytes += 4
        i += 1
      } else bytes += 3
    }
    return bytes
  }

  function buildWrappedCommand(argv, forwardStdin) {
    if (!wrapStdoutBound || maxBytes <= 0) return argv
    var wrapper = forwardStdin === true ? _boundWrapperWithStdin : _boundWrapper
    return ["bash", "-c", wrapper, "corner-bound", String(maxBytes + 1)].concat(argv)
  }

  function _terminateActive() {
    if (!running) {
      killTimer.stop()
      return
    }
    if (!termSent) {
      termSent = true
      signal(15)
      if (killDelayMs > 0) killTimer.restart()
    }
  }

  function _launchCommand(argv, token, stdinPayload) {
    var payload = typeof stdinPayload === "string" ? stdinPayload : ""
    activeRunId = token
    termSent = false
    killSent = false
    hasStarted = false
    hasExited = false
    hasStreamFinished = false
    settled = false
    lastExitCode = -1
    lastExitStatus = -1
    collectedText = ""
    collectedBytes = 0
    activeStdinPayload = payload
    pendingCommand = null
    killTimer.stop()
    if (timeoutMs > 0) deadlineTimer.restart()
    else deadlineTimer.stop()
    stdinEnabled = payload !== ""
    command = buildWrappedCommand(argv, payload !== "")
    running = true
  }

  // Starts argv if idle; ignores if already running unless replaceIfRunning is true.
  // Optional stdinPayload is delivered over stdin once started and cleared immediately.
  function startCommand(argv, replaceIfRunning, stdinPayload) {
    if (!Array.isArray(argv) || argv.length === 0) return false
    var payload = typeof stdinPayload === "string" ? stdinPayload : ""
    if (running || !settled) {
      if (!replaceIfRunning) return false
      runId += 1
      let nextToken = runId
      settled = true
      activeRunId = 0
      collectedText = ""
      collectedBytes = 0
      activeStdinPayload = ""
      deadlineTimer.stop()
      pendingCommand = { token: nextToken, argv: argv.slice(), stdinPayload: payload }
      _terminateActive()
      return true
    }
    runId += 1
    _launchCommand(argv.slice(), runId, payload)
    return true
  }

  function cancel() {
    pendingCommand = null
    activeStdinPayload = ""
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
    deadlineTimer.stop()
    if (running) _terminateActive()
    else killTimer.stop()
  }

  function _drainPending() {
    if (running || !pendingCommand) return
    var next = pendingCommand
    pendingCommand = null
    if (next.token !== runId) return
    Qt.callLater(function() {
      if (!proc || proc.running || proc.runId !== next.token) return
      proc._launchCommand(next.argv, next.token, next.stdinPayload || "")
    })
  }

  function _finish(ok, output, code, timedOut) {
    var emitToken = runId
    settled = true
    activeRunId = 0
    collectedText = ""
    collectedBytes = 0
    activeStdinPayload = ""
    deadlineTimer.stop()
    var payload = (ok || emitOutputOnFailure) ? output : ""
    Qt.callLater(function() {
      if (proc && proc.runId === emitToken) proc.completed(ok, payload, code, timedOut)
    })
    _drainPending()
  }

  function _maybeComplete(expectedRunId) {
    if (settled || expectedRunId === 0 || expectedRunId !== activeRunId) return
    if (!hasExited) return
    if (!isNormalExit(lastExitCode, lastExitStatus)) {
      if (!emitOutputOnFailure) {
        _finish(false, "", lastExitCode, false)
        return
      }
      if (!hasStreamFinished) return
      let failPayload = (maxBytes <= 0 || collectedBytes <= maxBytes) ? collectedText : ""
      _finish(false, failPayload, lastExitCode, false)
      return
    }
    if (!hasStreamFinished) return
    if (maxBytes > 0 && collectedBytes > maxBytes) {
      _finish(false, "", lastExitCode, false)
      return
    }
    _finish(true, collectedText, lastExitCode, false)
  }

  property Timer deadlineTimer: Timer {
    interval: Math.max(100, proc.timeoutMs)
    repeat: false
    onTriggered: {
      if (proc.settled || proc.activeRunId === 0) return
      let emitToken = proc.runId
      proc.settled = true
      proc.activeRunId = 0
      proc.collectedText = ""
      proc.collectedBytes = 0
      proc.activeStdinPayload = ""
      proc._terminateActive()
      Qt.callLater(function() {
        if (proc && proc.runId === emitToken) proc.completed(false, "", 124, true)
      })
    }
  }

  property Timer killTimer: Timer {
    interval: Math.max(100, proc.killDelayMs)
    repeat: false
    onTriggered: {
      if (proc.running && proc.activeRunId !== proc.runId && !proc.killSent) {
        proc.killSent = true
        proc.signal(9)
      }
    }
  }

  onStarted: {
    let payload = activeStdinPayload
    activeStdinPayload = ""
    if (!settled && activeRunId !== 0) {
      hasStarted = true
      if (payload !== "") write(payload)
    }
  }

  onExited: function(exitCode, exitStatus) {
    var expectedId = activeRunId
    if (settled || expectedId === 0 || !hasStarted) return
    hasExited = true
    lastExitCode = exitCode
    lastExitStatus = exitStatus
    _maybeComplete(expectedId)
  }

  onRunningChanged: {
    if (!running) {
      activeStdinPayload = ""
      deadlineTimer.stop()
      killTimer.stop()
      termSent = false
      killSent = false
      if (!settled && activeRunId !== 0 && !hasStarted) {
        let failedId = activeRunId
        Qt.callLater(function() {
          if (!proc || proc.settled || proc.activeRunId !== failedId || proc.running || proc.hasStarted) return
          proc._finish(false, "", -1, false)
        })
      } else {
        _drainPending()
      }
    }
  }

  Component.onDestruction: {
    cancel()
    deadlineTimer.stop()
    killTimer.stop()
  }

  stdout: StdioCollector {
    waitForEnd: true
    onStreamFinished: {
      var expectedId = proc.activeRunId
      if (proc.settled || expectedId === 0 || !proc.hasStarted) return
      proc.hasStreamFinished = true
      var hasBytes = data !== undefined && data !== null && typeof data.byteLength === "number"
      var byteCount = hasBytes ? data.byteLength : proc.utf8ByteLength(text)
      proc.collectedBytes = byteCount
      proc.collectedText = (proc.maxBytes <= 0 || byteCount <= proc.maxBytes) ? String(text || "") : ""
      proc._maybeComplete(expectedId)
    }
  }
}
