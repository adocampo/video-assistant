import { createI18n } from 'vue-i18n'
import en from './en.json'
import es from './es.json'

// Inglés de base; el usuario elige y se recuerda en localStorage.
const saved = localStorage.getItem('vass-locale') || 'en'

export const i18n = createI18n({
  legacy: false,
  locale: saved,
  fallbackLocale: 'en',
  messages: { en, es },
})

export function setLocale(lang) {
  i18n.global.locale.value = lang
  localStorage.setItem('vass-locale', lang)
}
