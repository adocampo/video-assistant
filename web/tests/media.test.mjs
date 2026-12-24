import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { releaseMedia } from '../src/lib/media.js'

test('releaseMedia drops the source, not just pauses', () => {
  const calls = []
  releaseMedia({
    pause: () => calls.push('pause'),
    removeAttribute: (a) => calls.push(`remove:${a}`),
    load: () => calls.push('load'),
  })
  assert.deepEqual(calls, ['pause', 'remove:src', 'load'])
  releaseMedia(null)
})

// in onUnmounted the template ref is already null: the release would be a no-op
test('the theme song releases its audio while the ref still exists', () => {
  const sfc = readFileSync(new URL('../src/components/HeroThemeSong.vue', import.meta.url), 'utf8')
  assert.match(sfc, /onBeforeUnmount\(\(\) => releaseMedia\(audio\.value\)\)/)
})
