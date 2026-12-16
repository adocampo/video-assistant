// The Trailer button's one decision: is there a provider that declared it
// resolves `yt:` refs? Declaration rules — dead, disabled and switched-off
// providers don't count, and no name is ever consulted.
import test from 'node:test'
import assert from 'node:assert/strict'
import { ytRefProvider } from '../src/lib/trailer.js'

const plugin = (id, over = {}) => ({
  id, state: 'ok', providers_detail: [], ...over,
})
const prov = (id, over = {}) => ({
  id, enabled: true, ref_prefixes: [], ...over,
})

test('the declaring provider wins, tagged with its plugin', () => {
  const list = [
    plugin('plex-ish', { providers_detail: [prov('files')] }),
    plugin('vass-youtube', { providers_detail: [
      prov('youtube_live', { ref_prefixes: ['live:'] }),
      prov('youtube', { ref_prefixes: ['yt:'] }),
    ] }),
  ]
  assert.deepEqual(ytRefProvider(list),
                   { provider: 'youtube', pluginId: 'vass-youtube' })
})

test('nobody declares yt: → no button', () => {
  const list = [plugin('other', { providers_detail: [prov('tve_live')] })]
  assert.equal(ytRefProvider(list), null)
  assert.equal(ytRefProvider([]), null)
  assert.equal(ytRefProvider(undefined), null)
})

test('dead plugins and switched-off providers do not count', () => {
  const list = [
    plugin('off', { state: 'disabled',
                    providers_detail: [prov('yt', { ref_prefixes: ['yt:'] })] }),
    plugin('broken', { state: 'failed',
                       providers_detail: [prov('yt2', { ref_prefixes: ['yt:'] })] }),
    plugin('quiet', { providers_detail: [
      prov('yt3', { ref_prefixes: ['yt:'], enabled: false })] }),
  ]
  assert.equal(ytRefProvider(list), null)
})
