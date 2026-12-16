// The Plugins hub is built by declaration alone: cards come from the
// providers that say they have sections, nothing from names. And the section
// paging offset rides the browse-style answer.
import test from 'node:test'
import assert from 'node:assert/strict'
import { hubCards, nextOffset } from '../src/lib/pluginhub.js'

const plugin = (id, over = {}) => ({
  id, name: id.toUpperCase(), state: 'ok', icon: `/api/plugins/${id}/icon`,
  providers_detail: [], ...over,
})
const prov = (id, over = {}) => ({
  id, title: id, media: '', browsable: false, detail: false,
  sections: false, enabled: true, ...over,
})

test('a provider with sections gets a card, tagged with its plugin', () => {
  const list = [plugin('vass-youtube', {
    providers_detail: [prov('youtube', { title: 'YouTube', sections: true }),
                       prov('youtube_live', { title: 'YouTube · Live' })],
  })]
  const cards = hubCards(list)
  assert.equal(cards.length, 1)
  assert.deepEqual(cards[0], {
    pluginId: 'vass-youtube', provider: 'youtube', title: 'YouTube',
    plugin: 'VASS-YOUTUBE', icon: '/api/plugins/vass-youtube/icon',
  })
})

test('dead, disabled and switched-off providers contribute nothing', () => {
  const list = [
    plugin('off', { state: 'disabled',
                    providers_detail: [prov('a', { sections: true })] }),
    plugin('broken', { state: 'failed',
                       providers_detail: [prov('b', { sections: true })] }),
    plugin('quiet', { providers_detail: [prov('c', { sections: true,
                                                    enabled: false })] }),
    plugin('plain', { providers_detail: [prov('d')] }),   // no sections: no card
  ]
  assert.deepEqual(hubCards(list), [])
})

test('several declaring providers, several cards; holes tolerated', () => {
  const list = [plugin('multi', {
    providers_detail: [prov('one', { sections: true }),
                       prov('two', { title: '', sections: true }),
                       null],
  })]
  const cards = hubCards(list)
  assert.deepEqual(cards.map((c) => c.provider), ['one', 'two'])
  // a provider without title falls back to the plugin name
  assert.equal(cards[1].title, 'MULTI')
})

test('garbage in, nothing out', () => {
  assert.deepEqual(hubCards(undefined), [])
  assert.deepEqual(hubCards([{}, plugin('x')]), [])
})

test('nextOffset walks the pages like browse does', () => {
  assert.equal(nextOffset({ offset: 0, items: [1, 2, 3] }), 3)
  assert.equal(nextOffset({ offset: 60, items: [1] }), 61)
  assert.equal(nextOffset({}), 0)
  assert.equal(nextOffset(null), 0)
})
