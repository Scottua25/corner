# Performance audit — 2026-11-28

## Second optimization round — follow-up

Bluetooth continues to use Quickshell's native adapter and device notifications. Discovery is now an explicit action in the Bluetooth view, with an `S` keyboard shortcut, and only panel-started discovery is stopped when the request ends or the view closes. Existing discovery by another client is not adopted as the panel's own. The bounded stop retry remains to handle a BlueZ start confirmation arriving after the panel closes.

Audio's input peak monitor was already visibility-gated. Panel-only PipeWire object trackers, physical-output resolution, availability helpers and model refreshes now run only while the audio view is open; pending panel-specific work is stopped on exit. Native graph changes trigger debounced availability checks. A 15-second visible-only fallback remains because the native node model does not provide all port/jack availability information, and the source helper is skipped unless an untyped node could require it. The dashboard retains its native default-sink bindings. No changes were made to Omarchy's shared services.

In a short live check with temporary instrumentation, opening Bluetooth left discovery off, requesting it started discovery, and both closing the panel and cancelling an active request stopped the panel-owned scan. With an available input, the audio peak monitor and availability timer were active while the audio view was open and inactive after closing; its trackers were likewise released. Instrumentation was removed and the unmodified committed implementation reactivated. These checks do not establish physical pairing, every audio device/port transition, audible volume behavior or meter rendering; those remain appropriate live tests. No comparative benchmark was repeated.

The brief review of remaining Corner timers found clock ticks, interaction timers, view-gated panel work, and enabled weather/calendar scheduling; no additional clear violation was changed. The historical baseline and first-round notes below remain useful for context, not new measurements.

## First optimization round — follow-up

The baseline below remains historical. Network details are fetched on entry and when the native connection changes; the verbose helper's reachability probes now run on a separate 30-second open-panel interval, while a lightweight byte-counter read runs every three seconds only in the network view. Signal fallback, band polling and captive-portal checks are also gated by panel visibility. Power no longer refreshes on dashboard activation: UPower and Quickshell's power-profile service supply the dashboard state, the profile list is retrieved on entering power management, and the remaining detailed helpers refresh only there. Weather now has a persistent update preference independent of card visibility; disabled weather keeps cached data and stops requests and refresh/retry timers.

Focused live checks used the existing active session, not a repeat of the comparison. Temporary runtime instrumentation confirmed network byte samples and both collection timers active in the open view and stopped after closing. During one eight-second open-power sample, a 0.1-second process-tree scan observed `omarchy-system-stats`, `top`, `omarchy-battery-status` and `upower`; none of those names appeared in a five-second sample after closing. Short-lived processes can be missed and these unequal short windows are not a quantitative before/after benchmark. The network scan likewise missed short-lived collectors, so timer and sample state, not process counts, establish that lifecycle check.

With weather disabled through a temporary preference, opening the view and forcing a refresh did not start a fetch or change the cached timestamp. The same check passed after a shell restart with weather disabled. Opening the enabled view with fresh data did not start a fetch in the observed two seconds. The original settings were restored byte-for-byte, including the prior enabled state. Visual interaction and longer-term scheduled refreshes still need user testing; these checks do not measure power savings or establish a network-request rate.

This is a baseline assessment, not an optimization or a release benchmark. Corner's idle process-group CPU and PSS were close to the stock-bar comparison in this short run. The open network, audio and power views are more promising targets for investigation than the idle dashboard. The measurements do not establish that any particular component caused the observed CPU use.

## Method

The single-monitor test system has an Intel i7-8550U, eight logical CPUs and approximately 15.5 GiB RAM. Each main configuration was restarted, allowed at least 15 seconds to settle, sampled idle for 20 seconds, then sampled for 20 seconds after opening network management and waiting another three seconds. Tests ran sequentially, once each, with normal background activity: the one-minute system load rose from 3.31 to 6.65 during the main comparison. These short samples identify leads, not statistically significant differences or a worst-case bound.

The stock comparison used Omarchy's packaged bar and default bar layout within this user's otherwise customized Omarchy session; it was not a pristine installation. The Island comparison used the existing modified Island checkout at `2cf881b` and the user's existing layout, with the native bar hidden. Island was launched directly from its existing installation, without running its service's setup or teardown hooks. The enabled Corner run used the existing user preferences. The closest available disabled comparison had calendar synchronization disabled and both cards hidden: **weather has no actual disable preference and its backend remained active**. A true weather-and-calendar-disabled comparison is unavailable without implementation changes.

The primary tables include the Omarchy shell launcher, its Quickshell process and observed descendants; the Island group additionally includes its separate Quickshell process and descendants. Shared system services, the compositor, kernel and GPU allocations are outside these groups. RSS sums can count shared pages more than once; PSS apportions them. Differences from stock compare whole configurations, not the isolated cost of a plugin. Memory was sampled from `/proc/*/smaps_rollup` approximately once per second. CPU includes user and system time; 100% is one logical CPU. CPU peaks are the highest one-second samples, not instantaneous peaks. Process-tree polling at 0.2-second intervals misses short-lived processes, so process counts are lower bounds. Context switches are sampled thread counters, not wakeups; changing threads can also escape the count.

Actual wakeups, timer firing counts, per-process network request frequency, GPU usage, frame timing and input-to-pixel latency were not reliably measurable with the available instrumentation. Neither an observed `curl`/`ping` process nor its absence establishes an exact request count. The network-panel IPC request was accepted in all configurations; Corner's selected view was confirmed by its status interface, but the other panels were not visually instrumented.

## Comparable process-group measurements

All memory values are MiB, CPU is percent of one logical CPU, and subprocess counts are observed starts per 20-second window. Context switches are voluntary plus involuntary per second.

| Configuration, idle | RSS mean / peak | PSS mean / peak | CPU mean / peak | Context switches/s | Starts ≥ |
|---|---:|---:|---:|---:|---:|
| Stock bar | 374.1 / 374.8 | 285.0 / 285.7 | 2.88 / 4.92 | 136.7 + 16.7 | 0 |
| Modified Island plus Omarchy | 621.0 / 636.5 | 435.0 / 438.0 | 10.30 / 27.21 | 249.8 + 39.4 | 35 |
| Corner, calendar off and cards hidden; weather still active | 364.6 / 365.9 | 290.1 / 291.0 | 2.74 / 3.96 | 137.0 + 16.6 | 0 |
| Corner, weather and calendar enabled | 365.7 / 367.1 | 291.0 / 292.0 | 2.70 / 3.96 | 135.4 + 17.4 | 0 |

The observed idle PSS differences from stock were +150.0 MiB for Island, +5.1 MiB for the Corner proxy and +6.0 MiB for enabled Corner. These are whole-group differences under the conditions above, not direct allocations by either plugin. A zero observed process count does not prove no short-lived process ran. In particular, the 20-second idle windows cannot characterize a 30-minute weather or 15-minute calendar schedule.

| Configuration, network panel | RSS mean / peak | PSS mean / peak | CPU mean / peak | Context switches/s | Starts ≥ |
|---|---:|---:|---:|---:|---:|
| Stock bar | 398.8 / 417.7 | 305.6 / 308.5 | 17.28 / 36.41 | 335.0 + 21.1 | 48 |
| Modified Island plus Omarchy | 636.0 / 654.6 | 448.0 / 450.7 | 25.48 / 54.35 | 409.1 + 50.0 | 99 |
| Corner proxy | 366.7 / 370.6 | 290.7 / 291.2 | 16.52 / 32.42 | 304.6 + 19.1 | 45 |
| Corner enabled | 369.0 / 372.9 | 292.6 / 293.6 | 16.25 / 34.41 | 314.8 + 17.9 | 38 |

At least five `ping` starts were observed in each Corner and stock network-panel window, and nine in the Island window. These are observed process starts, not measured packet or request rates. The apparent CPU increase alongside the panel and process activity warrants profiling; it does not establish a single cause.

## Other active measurements

These follow-up samples use the Quickshell process trees and descendants, **excluding the small Omarchy launcher**, so they are subtotals and should not be directly combined with the full-group figures above. The same 15-second startup settle, three-second panel settle and 20-second sampling window were used. Views were confirmed through IPC status.

| View | RSS mean / peak MiB | PSS mean / peak MiB | CPU mean / 1-second peak | Observed starts ≥ |
|---|---:|---:|---:|---:|
| Island dashboard | 624.9 / 627.4 | 444.1 / 446.6 | 10.92% / 34.97% | 37 |
| Corner dashboard | 365.3 / 366.0 | 293.7 / 294.4 | 2.87% / 4.91% | 0 |
| Corner audio | 365.6 / 366.1 | 293.2 / 293.8 | 11.27% / 20.44% | 9 |
| Corner power | 374.0 / 410.1 | 297.8 / 314.5 | 13.94% / 60.56% | 37 |

The audio sample showed approximately 725 voluntary and 21 involuntary context switches per second. This is not a wakeup measurement and does not identify the responsible thread. Four `top` starts were observed in the power-panel window.

Ten IPC open/close pairs gave Island open median/max 78.8/88.1 ms and close 79.2/86.3 ms; Corner open 91.4/126.9 ms and close 98.3/109.7 ms. Each timing includes starting a Quickshell IPC client and receiving its response. It is **not** animation completion, pointer responsiveness or visible-frame latency. A stock-bar dashboard equivalent was not available. Actual responsiveness still needs interactive frame-timing or input-to-pixel measurement.

In a separate ten-cycle open/close test, average PSS over the final five idle samples before and after the cycles changed from 445.4 to 447.1 MiB for Island, 286.1 to 297.4 MiB for the Corner proxy, and 285.9 to 294.4 MiB for enabled Corner. These Quickshell-tree subtotals are single batches; lazy initialization, caches, sharing and background variation can explain changes. They do not establish a leak. Repeat warmed batches at increasing cycle counts before drawing conclusions.

## Synchronization observations

Manual refreshes were sampled separately for 20 seconds with enabled Corner and its Quickshell tree. Weather averaged 3.55% CPU with an 18.83% one-second peak; RSS averaged/peaked at 373.1/375.1 MiB and PSS at 299.5/301.3 MiB. At least one `curl` process was observed. Weather's fetching flag was not captured at one-second resolution, so completion time and success are not established by that sample.

Calendar refresh averaged 5.00% CPU with a 35.27% one-second peak; RSS averaged/peaked at 373.7/411.6 MiB and PSS at 300.1/326.7 MiB. At least one Python process was observed; the syncing flag became active and later cleared without a reported failure. No calendar backend process remained after the operation. These are whole-tree measurements during activity, not isolated Python resource consumption, and do not establish network request counts. Successful feed retrieval does not guarantee Google has updated its feed.

## Prioritized source findings

1. **Network management polling.** [network/Panel.qml](network/Panel.qml#L904) launches `omarchy-network-status --verbose`; its open-view refresh timer runs every 1.5 seconds ([line 1006](network/Panel.qml#L1006)), alongside separate signal and band refreshes ([line 923](network/Panel.qml#L923), [line 969](network/Panel.qml#L969)). The installed verbose status helper includes gateway and external ping checks. Profile process and rendering costs separately, then consider supported event-driven network state and less frequent or on-demand reachability checks. Preserve connection and error-state accuracy; the sample alone does not prove polling accounts for all measured CPU.
2. **Power statistics and dashboard refresh.** [power/Panel.qml](power/Panel.qml#L209) runs multiple helpers on a five-second open-view timer ([line 232](power/Panel.qml#L232)); the installed system-stats helper invokes `top`. [Bar.qml](Bar.qml#L577) also calls `powerView.refresh()` on every dashboard opening. Investigate deferring panel-only statistics until needed, or using existing native service bindings and shared data. Preserve battery and profile state and measure any change.
3. **Audio view activity.** [audio/Panel.qml](audio/Panel.qml#L670) enables a PipeWire peak monitor while open, and [line 711](audio/Panel.qml#L711) periodically runs availability helpers. The open-view CPU and context-switch observations justify isolating the peak monitor, helper polling and rendering costs before selecting a remedy. Retain working meters and device status.
4. **Background weather work.** [weather/Panel.qml](weather/Panel.qml#L27) has an always-running minute timer and a startup refresh ([line 528](weather/Panel.qml#L528)); hiding its card does not disable the backend. Consider an explicit, correctly implemented opt-out and suspending unnecessary work while retaining cache and manual refresh. The proxy sample did not demonstrate measurable savings from hiding the card. Both forecast paths call `acceptWeather` ([line 411](weather/Panel.qml#L411), [line 475](weather/Panel.qml#L475)); inspect whether cache writes can be safely coalesced without changing failure or freshness semantics.
5. **Persistent views and calendar parsing.** The existing surface instantiates panels and data models persistently ([Bar.qml](Bar.qml#L398)). [calendar/Backend.qml](calendar/Backend.qml#L46) derives upcoming events, and its successful sync explicitly reloads the cache ([line 143](calendar/Backend.qml#L143)) while the file is also watched. Instrument before assuming duplicate parsing or retention; consider shared derived data or lazy expensive work only if measured, while preserving cached display, panel transitions and the persistent surface.
6. **Island comparison.** The installed Island `quickshell/shell.qml` contains recurring checks for theme and shelf state, recording/caffeine, camera use and reminders; the observed idle process starts included shell pipelines and `fuser`. These are plausible contributors to the difference, not a controlled attribution. Corner should not copy these polling paths without a measured need. The reference is the user's modified Island checkout at `2cf881b`.
7. **Rendering, memory and logging.** No frame profiling or allocation tracing was available, so hidden-item rendering, repeated allocations and memory retention remain hypotheses. The scan did not identify an obvious continuous Corner `console.log` loop; logging volume was not quantified. After the higher-yield panel work, profile warmed repeated cycles and representative screen transitions before changing animations or loading behavior.

## Restoration and next steps

The original shell configuration, Corner settings, calendar account data and cache files were restored byte-for-byte before restarting the original Corner configuration. Normal automatic refresh after restoration may update cache timestamps and contents. No personal events were modified, and no private feed addresses, credentials or event contents are recorded here. Corner was left active, with the existing Island installation preserved and its service inactive. The existing rollback mechanism was retained; it was not executed as a final destructive test.

Next, profile the open network, power and audio panels under repeated equivalent runs, then implement and remeasure one change at a time. Use a longer observation window for scheduled sync, capture request counts only with suitable privacy-preserving instrumentation, and obtain frame timing and an allocation curve if the necessary tools become available. Installation/update/rollback reliability and final regression remain subsequent release priorities.
