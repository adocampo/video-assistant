// The plugin-icon index, driven without a DOM (the project carries no DOM
// runner): a plugin's brand lives in its own package and the server answers
// GET /api/plugins/{id}/icon; the index is the core's ONLY way to a plugin's
// face — by plugin id, by one of its provider ids, or by display name (what
// a discover badge receives as source_name). A plugin that ships no icon is
// absent: lookup answers '' (no URL), and the view rides the neutral glyph.
// Run with: npm test (from web/).
import test from 'node:test'
import assert from 'node:assert/strict'
import { indexPluginIcons, lookupIcon } from '../src/lib/pluginIcons.js'

const ICON = '/api/plugins/va_tve/icon'

test('the index answers by plugin id, provider id and display name', () => {
  const idx = indexPluginIcons([
    { id: 'va_tve', name: 'RTVE Play', icon: ICON,
      providers: ['tve_live', 'tve_movies'] },
  ])
  assert.equal(lookupIcon(idx, 'va_tve'), ICON)
  assert.equal(lookupIcon(idx, 'tve_live'), ICON)
  assert.equal(lookupIcon(idx, 'tve_movies'), ICON)
  assert.equal(lookupIcon(idx, '', 'RTVE Play'), ICON)
})

test('handles are normalized: case and stray spaces are the same key', () => {
  const idx = indexPluginIcons([{ id: 'Va_TVE', name: ' RTVE Play ', icon: ICON }])
  assert.equal(lookupIcon(idx, 'va_tve'), ICON)
  assert.equal(lookupIcon(idx, 'VA_TVE'), ICON)
  assert.equal(lookupIcon(idx, '', 'rtve play'), ICON)
})

test('the exact handle wins over the display name', () => {
  const idx = indexPluginIcons([
    { id: 'va_tve', name: 'RTVE Play', icon: ICON, providers: ['tve_live'] },
    { id: 'other', name: 'Other', icon: '/api/plugins/other/icon',
      providers: ['tve_live'] },   // pathological: two plugins claim a provider
  ])
  assert.equal(lookupIcon(idx, 'other', 'RTVE Play'), '/api/plugins/other/icon')
  assert.equal(lookupIcon(idx, 'va_tve', ''), ICON)
})

test('no icon → no URL: the puzzle stays, nothing is invented', () => {
  const idx = indexPluginIcons([
    { id: 'plain', name: 'Plain Plugin', icon: '', providers: ['plain_tv'] },
    { id: 'none', name: 'No Field', providers: [] },
  ])
  assert.equal(lookupIcon(idx, 'plain'), '')
  assert.equal(lookupIcon(idx, 'plain_tv'), '')
  assert.equal(lookupIcon(idx, '', 'Plain Plugin'), '')
  assert.equal(lookupIcon(idx, 'none', 'No Field'), '')
})

test('unknown sources resolve to nothing — never a guessed brand', () => {
  const idx = indexPluginIcons([
    { id: 'va_tve', name: 'RTVE Play', icon: ICON, providers: ['tve_live'] },
  ])
  assert.equal(lookupIcon(idx, 'plex'), '')
  assert.equal(lookupIcon(idx, '', 'Dispatcharr'), '')
  assert.equal(lookupIcon(idx), '')
  assert.equal(lookupIcon(indexPluginIcons(null), 'va_tve'), '')
  assert.equal(lookupIcon(indexPluginIcons([]), 'va_tve'), '')
})
