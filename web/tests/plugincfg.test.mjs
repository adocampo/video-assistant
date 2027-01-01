// The pure side of plugin configuration: the generic form's initial fields
// and the navigable filter the «add source» popup rides on.
import test from 'node:test'
import assert from 'node:assert/strict'
import { configFields, navigablePlugins, loginSupported } from '../src/lib/plugincfg.js'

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

test('configFields: bool fields ride the switch truth', () => {
  const schema = [{ key: 'cw', type: 'bool', default: true },
                  { key: 'sr', type: 'bool', default: false }]
  // unset: the schema's default decides what the switch shows
  assert.deepEqual(configFields(schema, {}), { cw: true, sr: false })
  assert.deepEqual(configFields(schema), { cw: true, sr: false })
  // stored booleans ride as themselves
  assert.deepEqual(configFields(schema, { cw: false, sr: true }), { cw: false, sr: true })
  // legacy 'on'/'off' strings from the old text fields normalize
  assert.deepEqual(configFields(schema, { cw: 'off', sr: 'on' }), { cw: false, sr: true })
  // an empty string is unset, not off (plugins read '' as their default)
  assert.deepEqual(configFields(schema, { cw: '', sr: '' }), { cw: true, sr: false })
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

// The <router>/status login convention (owner capture 20-dic: va-pluto was
// offered «Iniciar sesión» by convention and the button died in a bare 405).
test('loginSupported: absent or true keeps the section — va-tve/va-yt untouched', () => {
  assert.equal(loginSupported({ version: '0.6.10', logged: true, user: 'me' }), true)
  assert.equal(loginSupported({ login: true, logged: false }), true)
  assert.equal(loginSupported({}), true)
  assert.equal(loginSupported(undefined), true)
})

test('loginSupported: `login: false` hides the section whole', () => {
  assert.equal(loginSupported({ login: false }), false)
  assert.equal(loginSupported({ login: false, version: '0.1.3' }), false)
})

test('loginSupported: false rules over every other key the status carries', () => {
  // a status that still reports a session changes nothing: false wins
  assert.equal(loginSupported({ login: false, logged: true, user: 'me' }), false)
  assert.equal(loginSupported({ login: false, logged_in: true }), false)
})

test('loginSupported: only the literal false — any other value keeps the old behavior', () => {
  assert.equal(loginSupported({ login: 0 }), true)
  assert.equal(loginSupported({ login: 'false' }), true)
  assert.equal(loginSupported({ login: null }), true)
})
