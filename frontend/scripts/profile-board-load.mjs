import { chromium } from '@playwright/test'

const required = (name) => {
  const value = process.env[name]
  if (!value) throw new Error(`${name} is required`)
  return value
}

const baseUrl = required('COSTRUCT_PROFILE_BASE_URL').replace(/\/$/, '')
const projectId = required('COSTRUCT_PROFILE_PROJECT_ID')
const accessToken = required('COSTRUCT_PROFILE_ACCESS_TOKEN')
const user = JSON.parse(required('COSTRUCT_PROFILE_USER_JSON'))
const requestedBoardId = (process.env.COSTRUCT_PROFILE_BOARD_ID || '').trim()
const projectSweep = process.env.COSTRUCT_PROFILE_PROJECT_SWEEP === '1'
if (projectSweep === Boolean(requestedBoardId)) {
  throw new Error('Set exactly one of COSTRUCT_PROFILE_BOARD_ID or COSTRUCT_PROFILE_PROJECT_SWEEP=1')
}
const samplesPerBoard = Math.max(7, Number(process.env.COSTRUCT_PROFILE_SAMPLES || 7))
const interactiveBudgetMs = Number(process.env.COSTRUCT_PROFILE_INTERACTIVE_BUDGET_MS || 500)
const interactiveP50BudgetMs = Number(process.env.COSTRUCT_PROFILE_INTERACTIVE_P50_BUDGET_MS || 500)
const interactiveP95BudgetMs = Number(process.env.COSTRUCT_PROFILE_INTERACTIVE_P95_BUDGET_MS || 500)
const apiBudgetMs = Number(process.env.COSTRUCT_PROFILE_API_BUDGET_MS || 150)
const detailBudgetMs = Number(process.env.COSTRUCT_PROFILE_DETAIL_BUDGET_MS || 500)
const decodedPayloadBudgetBytes = Number(process.env.COSTRUCT_PROFILE_DECODED_PAYLOAD_BUDGET_BYTES || 250 * 1_024)
const readyTimeoutMs = Number(process.env.COSTRUCT_PROFILE_READY_TIMEOUT_MS || 30_000)
const sampleDelayMs = Math.max(0, Number(process.env.COSTRUCT_PROFILE_SAMPLE_DELAY_MS || 1_000))
const includeDetails = process.env.COSTRUCT_PROFILE_DETAILS !== '0'
const probeDeferredDetail = process.env.COSTRUCT_PROFILE_DETAIL_PROBE !== '0'
const requireSelectionProbe = process.env.COSTRUCT_PROFILE_REQUIRE_SELECTION_PROBE === '1'
const selectionLongTaskBudgetMs = Number(process.env.COSTRUCT_PROFILE_SELECTION_LONG_TASK_BUDGET_MS || 200)
const waitForBackgroundHydration = process.env.COSTRUCT_PROFILE_WAIT_FOR_HYDRATION === '1'
const waitForFullSceneQuality = process.env.COSTRUCT_PROFILE_WAIT_FOR_FULL_SCENE === '1'
const referenceLatencyMs = Number(process.env.COSTRUCT_PROFILE_LATENCY_MS || 40)
const referenceThroughputMbps = Number(process.env.COSTRUCT_PROFILE_THROUGHPUT_MBPS || 50)

const percentile = (values, ratio) => {
  const ordered = [...values].sort((left, right) => left - right)
  return ordered[Math.max(0, Math.ceil(ordered.length * ratio) - 1)]
}

const summarizeTiming = (values) => {
  const measured = values.filter((value) => value != null)
  return measured.length ? {
    samples: measured.length,
    p50Ms: percentile(measured, 0.5),
    p95Ms: percentile(measured, 0.95),
    maxMs: Math.max(...measured),
  } : null
}

const summarizeMilestones = (samples) => ({
  shellReady: summarizeTiming(samples.map((sample) => sample.shellReadyMs)),
  paintSnapshotReady: summarizeTiming(samples.map((sample) => sample.paintSnapshotReadyMs)),
  firstViewportPaint: summarizeTiming(samples.map((sample) => sample.firstViewportPaintMs)),
  interactiveReady: summarizeTiming(samples.map((sample) => sample.interactiveReadyMs)),
  backgroundHydrationComplete: summarizeTiming(samples.map((sample) => sample.backgroundHydrationCompleteMs)),
})

const serverDuration = (header, name) => {
  const match = new RegExp(`(?:^|,)\\s*${name};dur=([0-9.]+)`).exec(header || '')
  return match ? Number(match[1]) : null
}

const boardTargets = projectSweep
  ? await (async () => {
      const response = await fetch(`${baseUrl}/api/v1/projects/${projectId}/boards`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      })
      if (!response.ok) throw new Error(`Could not list project boards: HTTP ${response.status}`)
      const boards = await response.json()
      if (!Array.isArray(boards) || boards.length === 0) throw new Error('Project sweep found no boards')
      return boards.map((board) => ({ id: String(board.id), name: String(board.name || board.id) }))
    })()
  : [{ id: requestedBoardId, name: requestedBoardId }]
const sampleTargets = boardTargets.flatMap((board) => (
  Array.from({ length: samplesPerBoard }, (_, index) => ({ ...board, boardSample: index + 1 }))
))
const browser = await chromium.launch({ headless: process.env.COSTRUCT_PROFILE_HEADED !== '1' })

const results = []
try {
  for (let index = 0; index < sampleTargets.length; index += 1) {
    const { id: boardId, name: boardName, boardSample } = sampleTargets[index]
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
    await context.addInitScript(() => {
      window.__costructLoadProfile = {
        longTasks: [],
        canvasInsertedMs: null,
        firstCanvasPresentMs: null,
      }
      try {
        new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) {
            window.__costructLoadProfile.longTasks.push({
              startMs: entry.startTime,
              durationMs: entry.duration,
            })
          }
        }).observe({ type: 'longtask', buffered: true })
      } catch {}
      const canvasPoll = window.setInterval(() => {
        const host = document.querySelector('.canvas-surface')
        const canvas = host?.shadowRoot?.querySelector('canvas.project-canvas')
        if (canvas && window.__costructLoadProfile.canvasInsertedMs === null) {
          window.__costructLoadProfile.canvasInsertedMs = performance.now()
        }
        if (Number(canvas?.dataset.presentedFrameCount || 0) > 0) {
          window.__costructLoadProfile.firstCanvasPresentMs = performance.now()
          window.clearInterval(canvasPoll)
        }
      }, 4)
    })
    const page = await context.newPage()
    const cdp = await context.newCDPSession(page)
    await cdp.send('Emulation.setHardwareConcurrencyOverride', { hardwareConcurrency: 4 })
    await cdp.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: referenceLatencyMs,
      downloadThroughput: referenceThroughputMbps * 1024 * 1024 / 8,
      uploadThroughput: referenceThroughputMbps * 1024 * 1024 / 8,
      connectionType: 'wifi',
    })
    let paintResponse = null
    let detailResponseCount = 0
    const diagnosticEvents = []
    page.on('console', (message) => {
      if (message.type() === 'error' || message.type() === 'warning') {
        diagnosticEvents.push(`console:${message.type()}:${message.text()}`)
      }
    })
    page.on('pageerror', (error) => diagnosticEvents.push(`pageerror:${error.message}`))
    page.on('requestfailed', (request) => {
      diagnosticEvents.push(`requestfailed:${request.method()}:${request.url()}:${request.failure()?.errorText || 'unknown'}`)
    })
    await page.route('**/api/v1/auth/refresh', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ access_token: accessToken, user }),
      })
    })
    page.on('response', (response) => {
      if (response.url().includes(`/api/v1/boards/${boardId}/snapshot?projection=paint`)) paintResponse = response
      if (response.url().includes(`/api/v1/boards/${boardId}/snapshot/details`)) detailResponseCount += 1
    })
    await page.goto(`${baseUrl}/projects/${projectId}/boards/${boardId}`, { waitUntil: 'domcontentloaded' })
    try {
      await page.waitForFunction(() => Boolean(document.documentElement.dataset.costructPageReadyMs), null, { timeout: readyTimeoutMs })
    } catch (error) {
      const pageState = await page.evaluate(() => ({
        url: window.location.href,
        title: document.title,
        bodyText: document.body.innerText.slice(0, 1_000),
        milestones: performance.getEntriesByType('mark')
          .filter((entry) => entry.name.startsWith('costruct:'))
          .map((entry) => ({ name: entry.name, startTime: entry.startTime })),
        canvasPresent: Boolean(document.querySelector('.canvas-surface')),
      })).catch((diagnosticError) => ({ diagnosticError: diagnosticError.message }))
      throw new Error(`Board ${boardId} sample ${boardSample} did not become interactive within ${readyTimeoutMs} ms: ${JSON.stringify({ pageState, diagnosticEvents: diagnosticEvents.slice(-20) })}`, { cause: error })
    }
    if (waitForBackgroundHydration) {
      await page.waitForFunction((activeBoardId) => (
        performance.getEntriesByName(`costruct:background-hydration-complete:${activeBoardId}`, 'mark').length > 0
      ), boardId, { timeout: 60_000 })
    }
    if (waitForFullSceneQuality) {
      await page.waitForFunction(() => {
        const host = document.querySelector('.canvas-surface')
        const canvas = host?.shadowRoot?.querySelector('canvas.project-canvas')
        return canvas?.dataset.sceneQuality === 'full'
      }, null, { timeout: 10_000 })
    }
    const browserMetrics = await page.evaluate((activeBoardId) => {
      const mark = (name) => performance.getEntriesByName(`costruct:${name}:${activeBoardId}`, 'mark')[0]?.startTime ?? null
      const canvasHost = document.querySelector('.canvas-surface')
      const canvas = canvasHost?.shadowRoot?.querySelector('canvas.project-canvas')
      const scriptResources = performance.getEntriesByType('resource')
        .filter((entry) => entry.name.includes('/assets/') && entry.name.endsWith('.js'))
        .sort((left, right) => right.duration - left.duration)
        .slice(0, 24)
        .map((entry) => ({
          name: entry.name.split('/').pop(),
          startMs: entry.startTime,
          durationMs: entry.duration,
          transferBytes: entry.transferSize,
          encodedBytes: entry.encodedBodySize,
        }))
      const navigation = performance.getEntriesByType('navigation')[0]
      const profile = window.__costructLoadProfile || {}
      return {
        shellReadyMs: mark('shell-ready'),
        paintSnapshotReadyMs: mark('paint-snapshot-ready'),
        firstViewportPaintMs: mark('first-viewport-paint'),
        interactiveReadyMs: mark('interactive-ready'),
        backgroundHydrationCompleteMs: mark('background-hydration-complete'),
        sceneBuildMs: Number(canvas?.getAttribute('data-scene-build-ms') || 0),
        framePresentMs: Number(canvas?.getAttribute('data-frame-present-ms') || 0),
        maximumFramePresentMs: Number(canvas?.getAttribute('data-maximum-frame-present-ms') || 0),
        rendererDrawCalls: Number(canvas?.getAttribute('data-renderer-last-frame-draw-calls') || 0),
        firstSceneBuildMs: Number(canvas?.getAttribute('data-first-scene-build-ms') || 0),
        sceneQuality: canvas?.getAttribute('data-scene-quality') || null,
        rendererPreparationStartedMs: Number(canvas?.getAttribute('data-renderer-preparation-started-ms') || 0),
        rendererPreparationReadyMs: Number(canvas?.getAttribute('data-renderer-preparation-ready-ms') || 0),
        engineMountStartedMs: Number(canvas?.getAttribute('data-mount-started-ms') || 0),
        engineCanvasInsertedMs: Number(canvas?.getAttribute('data-canvas-inserted-ms') || 0),
        totalNodes: Number(canvas?.getAttribute('data-scene-total-node-count') || 0),
        visibleNodes: Number(canvas?.getAttribute('data-scene-visible-node-count') || 0),
        totalEdges: Number(canvas?.getAttribute('data-scene-total-edge-count') || 0),
        visibleEdges: Number(canvas?.getAttribute('data-scene-visible-edge-count') || 0),
        canvasInsertedMs: profile.canvasInsertedMs ?? null,
        firstCanvasPresentMs: profile.firstCanvasPresentMs ?? null,
        navigationResponseMs: navigation?.responseEnd ?? null,
        domContentLoadedMs: navigation?.domContentLoadedEventEnd ?? null,
        longTasks: profile.longTasks || [],
        slowestScripts: scriptResources,
      }
    }, boardId)
    if (!paintResponse) throw new Error(`Board ${boardId} sample ${boardSample} did not observe the paint snapshot response`)
    const timing = await paintResponse.headerValue('server-timing') || ''
    const paintBody = await paintResponse.body()
    const paintPayload = JSON.parse(paintBody.toString())
    let detailPaintPayload = paintPayload
    if (paintPayload.paintStale) {
      const refreshedPaintResponse = await context.request.get(`${baseUrl}/api/v1/boards/${boardId}/snapshot/background-paint`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      })
      if (!refreshedPaintResponse.ok()) {
        throw new Error(`Board ${boardId} refreshed-paint probe failed: HTTP ${refreshedPaintResponse.status()}`)
      }
      detailPaintPayload = JSON.parse((await refreshedPaintResponse.body()).toString())
    }
    const deferredNodeIds = (detailPaintPayload.detailsDeferred || []).map((entry) => (
      typeof entry === 'number' ? detailPaintPayload.nodes?.[entry]?.[0] : entry
    )).filter(Boolean).map(String)
    const selectionTarget = probeDeferredDetail && deferredNodeIds.length
      ? await page.evaluate((candidateIds) => {
          const host = document.querySelector('.canvas-surface')
          const canvas = host?.shadowRoot?.querySelector('canvas.project-canvas')
          if (!canvas) return null
          let centers = {}
          try { centers = JSON.parse(canvas.dataset.canvasNodeCenters || '{}') } catch {}
          const bounds = canvas.getBoundingClientRect()
          for (const nodeId of candidateIds) {
            const center = centers[nodeId]
            if (!center) continue
            if (center.x < 24 || center.x > bounds.width - 24 || center.y < 24 || center.y > bounds.height - 24) continue
            return { nodeId, x: bounds.left + center.x, y: bounds.top + center.y }
          }
          return null
        }, deferredNodeIds)
      : null
    const deferredNodeId = selectionTarget?.nodeId || deferredNodeIds[0]
    let deferredDetailMs = null
    let deferredDetailBytes = null
    let deferredDetailTiming = ''
    let deferredDetailProbe = null
    let selectedDeferredNodeId = null
    let selectionReadyMs = null
    let selectionLongTaskMaxMs = null
    if (probeDeferredDetail && deferredNodeId) {
      const detailStartedAt = performance.now()
      let detailResponse
      if (selectionTarget) {
        deferredDetailProbe = 'selection'
        selectedDeferredNodeId = selectionTarget.nodeId
        const browserSelectionStartedAt = await page.evaluate(() => performance.now())
        const responsePromise = page.waitForResponse((response) => (
          response.url().includes(`/api/v1/boards/${boardId}/snapshot/details`)
          && response.request().method() === 'POST'
        ), { timeout: detailBudgetMs })
        await page.mouse.click(selectionTarget.x, selectionTarget.y)
        await page.getByRole('toolbar', { name: 'Selected node actions' }).waitFor({
          state: 'visible', timeout: detailBudgetMs,
        })
        selectionReadyMs = performance.now() - detailStartedAt
        detailResponse = await responsePromise
        await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))))
        selectionLongTaskMaxMs = await page.evaluate((startedAt) => Math.max(
          0,
          ...(window.__costructLoadProfile?.longTasks || [])
            .filter((entry) => entry.startMs >= startedAt)
            .map((entry) => entry.durationMs),
        ), browserSelectionStartedAt)
      } else {
        if (requireSelectionProbe) {
          throw new Error(`Board ${boardId} sample ${boardSample} has deferred details but no visible deferred node could be selected`)
        }
        deferredDetailProbe = 'api'
        detailResponse = await context.request.post(`${baseUrl}/api/v1/boards/${boardId}/snapshot/details`, {
          headers: { Authorization: `Bearer ${accessToken}` },
          data: {
            board_revision: detailPaintPayload.board.revision,
            node_ids: [String(deferredNodeId)],
            include_ancestors: true,
            detail_level: 'essential',
          },
        })
      }
      const detailBody = await detailResponse.body()
      deferredDetailMs = performance.now() - detailStartedAt
      deferredDetailBytes = detailBody.byteLength
      deferredDetailTiming = detailResponse.headers()['server-timing'] || ''
      if (!detailResponse.ok()) {
        throw new Error(`Board ${boardId} deferred-detail probe failed: HTTP ${detailResponse.status()}`)
      }
    }
    const sample = {
      sample: index + 1,
      boardId,
      boardName,
      boardSample,
      ...browserMetrics,
      detailResponseCount,
      snapshotDbMs: serverDuration(timing, 'snapshot_db'),
      snapshotPermissionsMs: serverDuration(timing, 'snapshot_permissions'),
      snapshotSerializeMs: serverDuration(timing, 'snapshot_serialize'),
      snapshotTotalMs: serverDuration(timing, 'snapshot_total'),
      compressionMs: serverDuration(timing, 'compression'),
      deferredDetailMs,
      deferredDetailBytes,
      deferredDetailProbe,
      selectedDeferredNodeId,
      selectionReadyMs,
      selectionLongTaskMaxMs,
      deferredDetailDbMs: serverDuration(deferredDetailTiming, 'details_db'),
      deferredDetailPermissionsMs: serverDuration(deferredDetailTiming, 'details_permissions'),
      deferredDetailSerializeMs: serverDuration(deferredDetailTiming, 'details_serialize'),
      deferredDetailServerTotalMs: serverDuration(deferredDetailTiming, 'details_total'),
      deferredDetailAppMs: serverDuration(deferredDetailTiming, 'app'),
      deferredDetailCompressionMs: serverDuration(deferredDetailTiming, 'compression'),
      compressedBytes: Number(await paintResponse.headerValue('content-length') || 0),
      decodedBytes: paintBody.byteLength,
    }
    if (sample.totalNodes > 0 && sample.visibleNodes < 1) {
      throw new Error(`Non-empty board ${boardId} sample ${boardSample} was marked interactive without visible canvas objects: ${JSON.stringify(sample)}`)
    }
    if (sample.firstViewportPaintMs == null) {
      throw new Error(`Board ${boardId} sample ${boardSample} became interactive without recording first viewport paint: ${JSON.stringify(sample)}`)
    }
    results.push(sample)
    await context.close()
    if (sampleDelayMs > 0 && index + 1 < sampleTargets.length) {
      await new Promise((resolve) => setTimeout(resolve, sampleDelayMs))
    }
  }
} finally {
  await browser.close()
}

const interactive = results.map((sample) => sample.interactiveReadyMs)
const api = results.map((sample) => sample.snapshotTotalMs).filter((value) => value != null)
const details = results.map((sample) => sample.deferredDetailMs).filter((value) => value != null)
const detailServer = results.map((sample) => sample.deferredDetailServerTotalMs).filter((value) => value != null)
const selections = results.map((sample) => sample.selectionReadyMs).filter((value) => value != null)
const selectionLongTasks = results.map((sample) => sample.selectionLongTaskMaxMs).filter((value) => value != null)
const summarize = (samples) => {
  const interactiveValues = samples.map((sample) => sample.interactiveReadyMs)
  const apiValues = samples.map((sample) => sample.snapshotTotalMs).filter((value) => value != null)
  const detailValues = samples.map((sample) => sample.deferredDetailMs).filter((value) => value != null)
  const detailServerValues = samples.map((sample) => sample.deferredDetailServerTotalMs).filter((value) => value != null)
  const selectionValues = samples.map((sample) => sample.selectionReadyMs).filter((value) => value != null)
  const selectionLongTaskValues = samples.map((sample) => sample.selectionLongTaskMaxMs).filter((value) => value != null)
  return {
    samples: samples.length,
    milestones: summarizeMilestones(samples),
    interactive: {
      p50Ms: percentile(interactiveValues, 0.5),
      p95Ms: percentile(interactiveValues, 0.95),
      maxMs: Math.max(...interactiveValues),
    },
    snapshot: apiValues.length ? {
      p50Ms: percentile(apiValues, 0.5),
      p95Ms: percentile(apiValues, 0.95),
      maxMs: Math.max(...apiValues),
    } : null,
    deferredDetail: detailValues.length ? {
      p50Ms: percentile(detailValues, 0.5),
      p95Ms: percentile(detailValues, 0.95),
      maxMs: Math.max(...detailValues),
    } : null,
    deferredDetailServer: detailServerValues.length ? {
      p50Ms: percentile(detailServerValues, 0.5),
      p95Ms: percentile(detailServerValues, 0.95),
      maxMs: Math.max(...detailServerValues),
    } : null,
    selection: selectionValues.length ? {
      ready: summarizeTiming(selectionValues),
      longTaskMaxMs: Math.max(...selectionLongTaskValues),
    } : null,
    payload: {
      decodedMaxBytes: Math.max(...samples.map((sample) => sample.decodedBytes)),
      compressedMaxBytes: Math.max(...samples.map((sample) => sample.compressedBytes)),
    },
  }
}
const summary = {
  ...(boardTargets.length === 1 ? { boardId: boardTargets[0].id } : {}),
  boardCount: boardTargets.length,
  samples: results.length,
  referenceProfile: {
    viewport: '1440x900', deviceScaleFactor: 1, hardwareConcurrency: 4,
    latencyMs: referenceLatencyMs, throughputMbps: referenceThroughputMbps,
  },
  budgets: {
    interactiveP50Ms: interactiveP50BudgetMs,
    interactiveP95Ms: interactiveP95BudgetMs,
    interactiveMaxMs: interactiveBudgetMs,
    snapshotP95Ms: apiBudgetMs,
    deferredDetailMaxMs: detailBudgetMs,
    selectionLongTaskMaxMs: selectionLongTaskBudgetMs,
    decodedPayloadBytes: decodedPayloadBudgetBytes,
  },
  milestones: summarizeMilestones(results),
  interactive: {
    p50Ms: percentile(interactive, 0.5),
    p95Ms: percentile(interactive, 0.95),
    maxMs: Math.max(...interactive),
  },
  snapshot: api.length ? {
    p50Ms: percentile(api, 0.5),
    p95Ms: percentile(api, 0.95),
    maxMs: Math.max(...api),
  } : null,
  deferredDetail: details.length ? {
    p50Ms: percentile(details, 0.5),
    p95Ms: percentile(details, 0.95),
    maxMs: Math.max(...details),
  } : null,
  deferredDetailServer: detailServer.length ? {
    p50Ms: percentile(detailServer, 0.5),
    p95Ms: percentile(detailServer, 0.95),
    maxMs: Math.max(...detailServer),
  } : null,
  selection: selections.length ? {
    ready: summarizeTiming(selections),
    longTaskMaxMs: Math.max(...selectionLongTasks),
  } : null,
  payload: {
    decodedMaxBytes: Math.max(...results.map((sample) => sample.decodedBytes)),
    compressedMaxBytes: Math.max(...results.map((sample) => sample.compressedBytes)),
  },
  boards: Object.fromEntries(boardTargets.map((board) => [
    board.id,
    { name: board.name, ...summarize(results.filter((sample) => sample.boardId === board.id)) },
  ])),
  ...(includeDetails ? { results } : {}),
}
process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`)

if (summary.interactive.maxMs >= interactiveBudgetMs) {
  throw new Error(`Interactive load budget failed: ${summary.interactive.maxMs.toFixed(1)}ms >= ${interactiveBudgetMs}ms`)
}
if (summary.interactive.p50Ms >= interactiveP50BudgetMs) {
  throw new Error(`Interactive p50 budget failed: ${summary.interactive.p50Ms.toFixed(1)}ms >= ${interactiveP50BudgetMs}ms`)
}
if (summary.interactive.p95Ms >= interactiveP95BudgetMs) {
  throw new Error(`Interactive p95 budget failed: ${summary.interactive.p95Ms.toFixed(1)}ms >= ${interactiveP95BudgetMs}ms`)
}
if (summary.snapshot && summary.snapshot.p95Ms >= apiBudgetMs) {
  throw new Error(`Snapshot p95 budget failed: ${summary.snapshot.p95Ms.toFixed(1)}ms >= ${apiBudgetMs}ms`)
}
if (summary.deferredDetail && summary.deferredDetail.maxMs >= detailBudgetMs) {
  throw new Error(`Deferred detail budget failed: ${summary.deferredDetail.maxMs.toFixed(1)}ms >= ${detailBudgetMs}ms`)
}
if (requireSelectionProbe && selections.length !== results.length) {
  throw new Error(`Selection probe coverage failed: ${selections.length} of ${results.length} samples selected a visible deferred object`)
}
if (summary.selection?.ready.maxMs >= detailBudgetMs) {
  throw new Error(`Selected-object readiness budget failed: ${summary.selection.ready.maxMs.toFixed(1)}ms >= ${detailBudgetMs}ms`)
}
if (summary.selection?.longTaskMaxMs >= selectionLongTaskBudgetMs) {
  throw new Error(`Selected-object long-task budget failed: ${summary.selection.longTaskMaxMs.toFixed(1)}ms >= ${selectionLongTaskBudgetMs}ms`)
}
const largestDecodedPayload = summary.payload.decodedMaxBytes
if (largestDecodedPayload >= decodedPayloadBudgetBytes) {
  throw new Error(`Decoded paint payload budget failed: ${largestDecodedPayload} bytes >= ${decodedPayloadBudgetBytes} bytes`)
}
