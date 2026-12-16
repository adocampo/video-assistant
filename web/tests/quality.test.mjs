// La escalera de resolución que el resolve anuncia (qualities) y la elección
// guardada que la ficha pre-selecciona: saneo para el v-select y honestidad
// con lo que cada vídeo ofrece de verdad.
import test from 'node:test'
import assert from 'node:assert/strict'
import { qualityChoices, savedQuality } from '../src/lib/quality.js'

test('qualityChoices: sanitized ascending, labels filled, junk out', () => {
  assert.deepEqual(
    qualityChoices([{ q: 480, label: '480p' }, { q: 240 }, { q: 720 }]),
    [{ title: '240p', value: '240' }, { title: '480p', value: '480' },
     { title: '720p', value: '720' }])
  // duplicates collapse, junk rides off, a numeric string still counts
  assert.deepEqual(
    qualityChoices([{ q: 240 }, { q: '240' }, { q: 'nope' }, 'basura',
                    { q: -1 }, { q: 0 }, null]),
    [{ title: '240p', value: '240' }])
  // a custom label stands; nothing announced is no selector
  assert.deepEqual(qualityChoices([{ q: 360, label: '360p · Show' }]),
                   [{ title: '360p · Show', value: '360' }])
  assert.deepEqual(qualityChoices(undefined), [])
  assert.deepEqual(qualityChoices('no es lista'), [])
})

test('savedQuality: the saved pick sticks only over a ladder that offers it', () => {
  const choices = qualityChoices([{ q: 240 }, { q: 480 }])
  assert.equal(savedQuality({ q: '480' }, choices), '480')
  assert.equal(savedQuality({ q: 480 }, choices), '480')
  // a 720 saved on another video must not ride this one
  assert.equal(savedQuality({ q: '720' }, choices), '')
  // nothing saved (or junk) is the plugin's own floor
  assert.equal(savedQuality(undefined, choices), '')
  assert.equal(savedQuality({}, choices), '')
  assert.equal(savedQuality({ q: 'nope' }, choices), '')
})
