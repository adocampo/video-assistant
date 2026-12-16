// The pure side of plugin configuration: the generic form's initial fields
// and the navigable filter the «add source» popup rides on.
import test from 'node:test'
import assert from 'node:assert/strict'
import { configFields, navigablePlugins } from '../src/lib/plugincfg.js'

test('configFields: one field per schema key, current values in, gaps empty', () => {
  const schema = [{ key: 'user' }, { key: 'pass' }, { key: 'chans' }]
  assert.deepEqual(configFields(schema, { user: 'me', chans: 'a,b' }),
                   { user: 'me', pass: '', chans: 'a,b' })
})

test('configFields survives the empty shapes', () => {
  assert.deepEqual(configFields(undefined, { a: 1 }), {})
  assert.deepEqual(configFields([{ key: 'x' }]), { x: '' })
  assert.deepEqual(configFields([{ key: 'x' }], null), { x: '' })
})

test('configFields keeps a stored false or zero (only missing keys default)', () => {
  assert.deepEqual(configFields([{ key: 'n' }], { n: 0 }), { n: 0 })
  assert.deepEqual(configFields([{ key: 'b' }], { b: false }), { b: false })
})

test('navigablePlugins drops only the explicit opt-out', () => {
  const list = [
    { id: 'a' },                       // no declaration: a source like any other
    { id: 'b', navigable: true },
    { id: 'c', navigable: false },     // capabilities.browse: false
  ]
  assert.deepEqual(navigablePlugins(list).map((p) => p.id), ['a', 'b'])
  assert.deepEqual(navigablePlugins([]), [])
  assert.deepEqual(navigablePlugins(undefined), [])
})
