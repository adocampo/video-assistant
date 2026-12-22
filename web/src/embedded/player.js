// Embedded player page entry (V1): the /player/demo development page.
// Deliberately tiny — no Vue, no SPA router, no catalog, no global state.
// It owns exactly one Shaka instance and must be able to release it (and
// its listeners) even if the load never finished.
import shaka from 'shaka-player'
import { DEMO, demoConfig, describeError, pageMode, selectDemoSubtitles } from './player-core.js'

const video = document.getElementById('video')
const titleEl = document.getElementById('title')
const statusEl = document.getElementById('status')
const errEl = document.getElementById('err')
const tapBtn = document.getElementById('tap')
const closeBtn = document.getElementById('close')

let player = null
let finished = false

const setStatus = (t) => { statusEl.textContent = t }
const showError = (text) => {
  statusEl.hidden = true
  errEl.hidden = false
  errEl.textContent = text
}

function fail(err) {
  const d = describeError(err)
  if (d.kind === 'gesture') return askForTap()
  showError(d.text)
  destroy()
}

function askForTap() {
  setStatus('')
  tapBtn.hidden = false
}

async function tryPlay() {
  try {
    await video.play()
    setStatus('')
  } catch (e) {
    if (describeError(e).kind === 'gesture') askForTap()
    else fail(e)
  }
}

// Release everything safe to release, any time: before, during or after
// the load. Double destroy must be harmless.
function destroy() {
  tapBtn.hidden = true
  const p = player
  player = null
  if (p) p.destroy().catch(() => {})
}

async function start() {
  const mode = pageMode(location.pathname)
  if (mode === 'launch') return showError('This launch page is no longer active')
  if (mode !== 'demo') return showError('Nothing to play here')
  titleEl.textContent = DEMO.title
  try {
    if (!shaka.Player.isBrowserSupported())
      return showError('This browser cannot play protected video')
    shaka.polyfill.installAll()
    player = new shaka.Player()
    await player.attach(video)
    player.configure(demoConfig(window.innerWidth))
    await player.load(DEMO.mpd)
    selectDemoSubtitles(player)
    await tryPlay()
  } catch (e) {
    if (player === null) return // already torn down by close
    fail(e)
  }
}

tapBtn.addEventListener('click', async () => {
  tapBtn.hidden = true
  await tryPlay()
})

video.addEventListener('ended', () => {
  finished = true
  setStatus('Finished')
})
video.addEventListener('error', () => {
  if (!finished) showError('The video stopped unexpectedly')
})

closeBtn.addEventListener('click', () => {
  destroy()
  window.close() // only honored when the renderer opened this window
  // still here: the page is inert, say so instead of pretending
  finished = true
  setStatus('Closed — you can leave this page')
})

// the renderer may tear the page down at any moment: give Shaka the chance
window.addEventListener('pagehide', destroy)

start()
