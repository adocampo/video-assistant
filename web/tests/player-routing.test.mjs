// El filtro central de destinos (§V4.2): una sola función, reutilizada por
// todos los selectores. El backend sigue siendo la autoridad — este filtro
// solo retiene un destino cuando SABE que el contenido está protegido y el
// destino no puede tomarlo. Sin conocimiento fabricado: DRM desconocido →
// el backend decide.
import test from 'node:test'
import assert from 'node:assert/strict'
import { itemDrm, destinoOcupado, destinosDisponibles } from '../src/lib/destinos.js'

const show = (extra = {}) => ({
  id: 1, kind: 'techo5', name: 'Despacho', profile: 'HA',
  webplayer: { enabled: true, installed: true, ready: false,
               key_systems: [], reason: 'renderer down',
               reason_code: 'renderer_down', ...extra },
})

// --- itemDrm: el conocimiento honesto que trae la tarjeta ---------------------

test('itemDrm: el campo drm de la tarjeta es un keySystem string', () => {
  assert.equal(itemDrm({ drm: 'com.widevine.alpha' }), 'com.widevine.alpha')
  assert.equal(itemDrm({ drm: { keySystem: 'com.widevine.alpha' } }),
               'com.widevine.alpha')
})

test('itemDrm: sin anuncio no hay conocimiento (DRM desconocido)', () => {
  assert.equal(itemDrm({}), '')
  assert.equal(itemDrm(null), '')
  assert.equal(itemDrm({ drm: '' }), '')
  assert.equal(itemDrm({ drm: null }), '')
  assert.equal(itemDrm({ drm: 42 }), '')
})

// --- destinoOcupado: la regla honesta -----------------------------------------

test('el navegador propio toma todo (DRM incluido, Shaka + Widevine)', () => {
  const br = { id: 2, kind: 'browser', name: 'Web' }
  assert.deepEqual(destinoOcupado(br, { drm: 'com.widevine.alpha' }),
                   { ok: true, code: '' })
  assert.deepEqual(destinoOcupado(br, null), { ok: true, code: '' })
})

test('los dispositivos nativos mantienen su camino legacy', () => {
  const ha = { id: 3, kind: 'ha', name: 'Panel' }
  assert.deepEqual(destinoOcupado(ha, { drm: 'com.widevine.alpha' }),
                   { ok: true, code: '' })
})

test('un Show listo toma contenido protegido', () => {
  const ok = show({ ready: true, reason_code: '', key_systems: ['com.widevine.alpha'] })
  assert.deepEqual(destinoOcupado(ok, { drm: 'com.widevine.alpha' }),
                   { ok: true, code: '' })
})

test('un Show NO listo retiene contenido protegido CON su motivo', () => {
  const r = destinoOcupado(show(), { drm: 'com.widevine.alpha' })
  assert.equal(r.ok, false)
  assert.equal(r.code, 'renderer_down')   // el motivo del summary, traducible
})

test('DRM desconocido → el destino queda seleccionable (el backend decide)', () => {
  // la regla que evita el selector mentiroso: sin anuncio no se fabrica
  // conocimiento, y el backend (la autoridad) tiene la última palabra
  assert.deepEqual(destinoOcupado(show(), null), { ok: true, code: '' })
  assert.deepEqual(destinoOcupado(show(), {}), { ok: true, code: '' })
  assert.deepEqual(destinoOcupado(show(), { drm: '' }), { ok: true, code: '' })
})

test('un Show sin summary de webplayer queda seleccionable', () => {
  const p = { id: 4, kind: 'techo5', name: 'Sin summary' }
  assert.deepEqual(destinoOcupado(p, { drm: 'com.widevine.alpha' }),
                   { ok: true, code: '' })
})

test('un destino nulo no está disponible', () => {
  assert.equal(destinoOcupado(null).ok, false)
})

// --- destinosDisponibles: la vista del selector -------------------------------

test('destinosDisponibles anota cada destino y conserva el orden', () => {
  const lista = [
    { id: 1, kind: 'browser', name: 'Web' },
    show(),
    { id: 3, kind: 'ha', name: 'Panel' },
  ]
  const out = destinosDisponibles(lista, { drm: 'com.widevine.alpha' })
  assert.equal(out.length, 3)
  assert.deepEqual(out.map((d) => d.ok), [true, false, true])
  assert.equal(out[1].code, 'renderer_down')
  assert.equal(out[0].p.name, 'Web')     // el jugador viaja intacto
})

test('destinosDisponibles con lista vacía o nula no explota', () => {
  assert.deepEqual(destinosDisponibles([], null), [])
  assert.deepEqual(destinosDisponibles(null, null), [])
})