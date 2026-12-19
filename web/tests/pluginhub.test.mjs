// The Plugins hub is built by declaration alone: cards come from the
// providers that say they have sections, nothing from names. And the section
// paging offset rides the browse-style answer.
import test from 'node:test'
import assert from 'node:assert/strict'
import { hubCards, mainSection, nextOffset, pluginNavItems,
         firstHubPath } from '../src/lib/pluginhub.js'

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

// the Plugins sidebar group is exactly these entries: one flat row per
// declaring provider, opening its section view directly — no hub row, no
// Transcodificación, no Home Assistant (those live in Ajustes)
test('nav items: one flat entry per declaring provider, section view direct', () => {
  const list = [plugin('va-yt', {
    providers_detail: [prov('youtube', { title: 'YouTube', sections: true })],
  })]
  const items = pluginNavItems(list)
  assert.equal(items.length, 1)
  assert.deepEqual(items[0], {
    to: '/plugins/va-yt/youtube', label: 'YouTube',
    img: '/api/plugins/va-yt/icon', icon: 'puzzle',
  })
})

test('nav items follow the hub rules and encode their route', () => {
  const list = [plugin('p lugin', {
    providers_detail: [prov('a b', { sections: true }),
                       prov('off', { sections: true, enabled: false })],
  }), plugin('dead', { state: 'failed',
                       providers_detail: [prov('z', { sections: true })] })]
  const items = pluginNavItems(list)
  assert.deepEqual(items.map((i) => i.to), ['/plugins/p%20lugin/a%20b'])
  assert.deepEqual(pluginNavItems([]), [])
  assert.deepEqual(pluginNavItems(undefined), [])
})

test('nextOffset walks the pages like browse does', () => {
  assert.equal(nextOffset({ offset: 0, items: [1, 2, 3] }), 3)
  assert.equal(nextOffset({ offset: 60, items: [1] }), 61)
  assert.equal(nextOffset({}), 0)
  assert.equal(nextOffset(null), 0)
})

// the tabbed view lands on the provider's main section: the flag decides,
// the first of the list is the honest default when nobody declares
test('mainSection: the declared main lands, first stands when nobody declares', () => {
  assert.equal(mainSection([{ id: 'subs' }, { id: 'recs', main: true },
                            { id: 'later' }]), 'recs')
  assert.equal(mainSection([{ id: 'subs' }, { id: 'recs' }]), 'subs')
  // several declaring main: the first declaration wins, no argument
  assert.equal(mainSection([{ id: 'a', main: true }, { id: 'b', main: true }]), 'a')
  assert.equal(mainSection([]), '')
  assert.equal(mainSection(undefined), '')
  assert.equal(mainSection([null, { id: 'x' }]), 'x')   // holes tolerated
})

// the old /plugins card view died with the 19-dic lot: the route is only a
// door now, and it points at the first declared plugin's tabs (the sidebar
// entry is the parent — the tabbed view is the root)
test('firstHubPath: the old hub route lands on the first declared tabs view', () => {
  const list = [plugin('vass-youtube', {
    providers_detail: [prov('youtube', { sections: true }),
                       prov('youtube_live', { sections: true })],
  })]
  assert.equal(firstHubPath(list), '/plugins/vass-youtube/youtube')
  // ids with characters that must not break the path get encoded
  const odd = [plugin('a b', { providers_detail: [prov('c/d', { sections: true })] })]
  assert.equal(firstHubPath(odd), '/plugins/a%20b/c%2Fd')
  // nothing declares sections (or the list is unreadable): nothing to land on
  assert.equal(firstHubPath([]), '')
  assert.equal(firstHubPath(undefined), '')
  assert.equal(firstHubPath([plugin('x', { state: 'failed',
    providers_detail: [prov('p', { sections: true })] })]), '')
})
