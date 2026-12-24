import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

// webplayer.js pulls in browser-only players, so the contract is checked on
// the source: a stop replaces the element, switching streams must not (the
// autoplay permission rides on it).
const src = readFileSync(new URL('../src/lib/webplayer.js', import.meta.url), 'utf8')
const body = (name) => src.slice(src.indexOf(`function ${name}(`)).split('\n}\n')[0]

test('stopWeb takes the used <video> off the page', () => {
  assert.match(body('stopWeb'), /unload\(\)[\s\S]*video\.replaceWith\(fresh\)\s*\n\s*attachVideo\(fresh\)/)
})

test('a new stream reuses the element', () => {
  assert.match(body('playWeb'), /\bunload\(\)/)
  assert.doesNotMatch(body('playWeb'), /stopWeb\(\)/)
})

test('a finished video lets go too', () => {
  assert.match(src, /addEventListener\('ended',[^\n]*stopWeb\(\)/)
})
